from contextlib import asynccontextmanager
import io
import os
from pathlib import Path
import re
import sqlite3
from typing import Optional

import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from google.genai import types
from pypdf import PdfReader, PdfWriter

from rag_store import LocalVectorStore, SUPPORTED_EXTENSIONS

# Cargar variables de entorno (.env)
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATOS_DIR = BASE_DIR / "datos_servidor"
ACERVO_DIR = Path(os.getenv("ACERVO_DIR", str(DATOS_DIR / "acervo"))).resolve()
VECTOR_DB_PATH = DATOS_DIR / "acervo_vectores.db"

client = genai.Client()  # Toma GEMINI_API_KEY automáticamente


# --- CAPA DE SEGURIDAD: Pseudonimización reversible ---
def sanitizar_contexto(texto: str, mapa_existente: Optional[dict] = None) -> tuple[str, dict]:
    mapa_reversion = dict(mapa_existente) if mapa_existente else {}
    contador = len(mapa_reversion)

    def reemplazar(match, etiqueta):
        nonlocal contador
        valor_real = match.group(0)
        for k, v in mapa_reversion.items():
            if v == valor_real:
                return k
        contador += 1
        token = f"[{etiqueta}_{contador}]"
        mapa_reversion[token] = valor_real
        return token

    # Enmascarar RFCs mexicanos
    texto = re.sub(
        r"\b[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}\b",
        lambda m: reemplazar(m, "RFC"),
        texto,
    )
    # Enmascarar Correos electrónicos
    texto = re.sub(
        r"\b[\w\.-]+@[\w\.-]+\.\w{2,4}\b",
        lambda m: reemplazar(m, "EMAIL"),
        texto,
    )
    return texto, mapa_reversion


def restaurar_respuesta(texto: str, mapa_reversion: dict) -> str:
    for token, valor_real in mapa_reversion.items():
        texto = texto.replace(token, valor_real)
    return texto


# --- CAPA DE SANITIZACIÓN DE ARCHIVOS ADJUNTOS ---
def limpiar_pdf_bytes(contenido: bytes) -> io.BytesIO:
    reader = PdfReader(io.BytesIO(contenido))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.add_metadata({})
    if "/Metadata" in writer._root_object:
        del writer._root_object["/Metadata"]
    buffer = io.BytesIO()
    writer.write(buffer)
    buffer.seek(0)
    return buffer


def limpiar_excel_bytes(contenido: bytes) -> io.BytesIO:
    df = pd.read_excel(io.BytesIO(contenido))
    cols_sensibles = ["rfc", "curp", "salario", "cuenta_clabe", "telefono", "correo", "email"]
    df_limpio = df.drop(
        columns=[c for c in df.columns if str(c).strip().lower() in cols_sensibles],
        errors="ignore",
    )
    buffer = io.BytesIO(df_limpio.to_csv(index=False).encode("utf-8"))
    buffer.seek(0)
    return buffer


# --- CAPA DE DATOS: Lectura de BD, Archivos locales y Base Vectorial ---
rag_store = LocalVectorStore(
    carpeta_acervo=ACERVO_DIR,
    ruta_db=VECTOR_DB_PATH,
    genai_client=client,
    sanitizador=sanitizar_contexto,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    resumen = rag_store.sincronizar_carpeta()
    print(
        f"[ACERVO] Sincronizado en '{ACERVO_DIR}' | "
        f"Docs: {resumen['total_documentos']} | Nuevos/Act: {resumen['indexados']} | Omitidos: {resumen['omitidos']}"
    )
    yield


app = FastAPI(title="Asistente Interno con Gemini", lifespan=lifespan)

# Permitir peticiones desde el servidor de desarrollo de React (Vite)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def obtener_contexto_servidor() -> str:
    ruta_txt = DATOS_DIR / "politicas.txt"
    politicas = ""
    if ruta_txt.exists():
        politicas = ruta_txt.read_text(encoding="utf-8")

    ruta_db = DATOS_DIR / "empresa.db"
    tabla_ventas = ""
    if ruta_db.exists():
        conn = sqlite3.connect(str(ruta_db))
        df = pd.read_sql_query("SELECT cliente, rfc, producto, monto, estatus FROM ventas", conn)
        conn.close()
        tabla_ventas = df.to_markdown(index=False)

    return f"=== POLÍTICAS INTERNAS ===\n{politicas}\n\n=== REGISTRO DE VENTAS ===\n{tabla_ventas}"


def _estado_acervo() -> dict:
    docs = rag_store.listar_documentos()
    return {
        "carpeta_disco": str(rag_store.carpeta_acervo),
        "ruta_db_vectorial": str(rag_store.ruta_db),
        "extensiones_soportadas": sorted(SUPPORTED_EXTENSIONS),
        "total_documentos": len(docs),
        "total_chunks": sum(d["num_chunks"] for d in docs),
        "documentos": docs,
    }


@app.get("/api/acervo")
async def listar_acervo():
    return _estado_acervo()


@app.post("/api/acervo/subir")
async def subir_al_acervo(archivos: list[UploadFile] = File(...)):
    guardados = []
    rechazados = []

    for archivo in archivos:
        nombre_seguro = Path(archivo.filename or "").name.strip()
        if not nombre_seguro:
            continue
        ext = Path(nombre_seguro).suffix.lower()
        if ext not in SUPPORTED_EXTENSIONS:
            rechazados.append(f"{nombre_seguro} (extensión no soportada)")
            continue

        contenido = await archivo.read()
        destino = (rag_store.carpeta_acervo / nombre_seguro).resolve()
        if not destino.is_relative_to(rag_store.carpeta_acervo):
            rechazados.append(f"{nombre_seguro} (nombre inválido)")
            continue

        destino.write_bytes(contenido)
        guardados.append(nombre_seguro)

    resumen = rag_store.sincronizar_carpeta()
    return {
        "guardados": guardados,
        "rechazados": rechazados,
        "resumen": resumen,
        **_estado_acervo(),
    }


@app.post("/api/acervo/reindexar")
async def reindexar_acervo(forzar: bool = Query(False)):
    resumen = rag_store.sincronizar_carpeta(forzar=forzar)
    return {
        "resumen": resumen,
        **_estado_acervo(),
    }


@app.delete("/api/acervo")
async def eliminar_del_acervo(ruta: str = Query(...)):
    try:
        eliminado = rag_store.eliminar_documento(ruta)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not eliminado:
        raise HTTPException(status_code=404, detail="Documento no encontrado en el acervo.")
    return _estado_acervo()


@app.post("/api/chat")
async def chatear(
    mensaje: str = Form(...),
    modo: str = Form("interno"),
    archivo: Optional[UploadFile] = File(None),
):
    archivo_gemini = None
    try:
        modo_normalizado = "internet" if modo == "internet" else "interno"
        mapa_tokens = {}
        documentos_usados = []

        if modo_normalizado == "interno":
            contexto_crudo = obtener_contexto_servidor()

            fragmentos_acervo = rag_store.buscar(mensaje, top_k=5)
            if fragmentos_acervo:
                bloques = []
                vistos = set()
                for frag in fragmentos_acervo:
                    bloques.append(
                        f"[Documento: {frag['nombre_doc']} | {frag['ubicacion']}]\n{frag['contenido']}"
                    )
                    clave = (frag["nombre_doc"], frag["ubicacion"])
                    if clave not in vistos:
                        vistos.add(clave)
                        documentos_usados.append(
                            {
                                "nombre": frag["nombre_doc"],
                                "ubicacion": frag["ubicacion"],
                                "score": frag["score"],
                            }
                        )
                contexto_crudo += "\n\n=== FRAGMENTOS RELEVANTES DEL ACERVO DOCUMENTAL ===\n" + "\n\n".join(bloques)

            contexto_seguro, mapa_tokens = sanitizar_contexto(contexto_crudo, mapa_tokens)
            pregunta_segura, mapa_tokens = sanitizar_contexto(mensaje, mapa_tokens)

            print("\n--- MODO 100% INTERNO | CONTEXTO ENVIADO A GEMINI (SANITIZADO) ---")
            print(contexto_seguro)

            prompt = f"""
            Eres un asistente analítico corporativo. Responde en formato Markdown claro (usa tablas si comparas datos)
            usando ÚNICAMENTE la información interna proporcionada (políticas, ventas, fragmentos del acervo documental) y el archivo adjunto si existe.
            Cuando utilices información del acervo documental, cita el nombre del documento y su ubicación (ej. página u hoja).
            Si un dato está enmascarado como [RFC_1] o [EMAIL_1], úsalo tal cual en tu respuesta sin modificar los corchetes.

            {contexto_seguro}

            Pregunta del usuario: {pregunta_segura}
            """
            config_gemini = None
        else:
            pregunta_segura, mapa_tokens = sanitizar_contexto(mensaje, mapa_tokens)

            print("\n--- MODO 100% MODELO + INTERNET | CONSULTA ENVIADA A GEMINI ---")
            print(pregunta_segura)

            prompt = f"""
            Eres un asistente inteligente con acceso completo a tu conocimiento y búsqueda en internet en tiempo real.
            Responde en formato Markdown claro, completo y actualizado. Si hay un archivo adjunto, analízalo también.
            Si un dato está enmascarado como [RFC_1] o [EMAIL_1], úsalo tal cual en tu respuesta sin modificar los corchetes.

            Pregunta del usuario: {pregunta_segura}
            """
            config_gemini = types.GenerateContentConfig(
                tools=[types.Tool(google_search=types.GoogleSearch())]
            )

        contenidos_gemini = [prompt]

        if archivo and archivo.filename:
            bytes_archivo = await archivo.read()
            nombre = archivo.filename.lower()

            if nombre.endswith(".pdf"):
                buffer_limpio = limpiar_pdf_bytes(bytes_archivo)
                archivo_gemini = client.files.upload(
                    file=buffer_limpio,
                    config=types.UploadFileConfig(
                        mime_type="application/pdf",
                        display_name="adjunto.pdf",
                    ),
                )
                contenidos_gemini.append(archivo_gemini)

            elif nombre.endswith((".xlsx", ".xls")):
                buffer_limpio = limpiar_excel_bytes(bytes_archivo)
                archivo_gemini = client.files.upload(
                    file=buffer_limpio,
                    config=types.UploadFileConfig(
                        mime_type="text/csv",
                        display_name="adjunto.csv",
                    ),
                )
                contenidos_gemini.append(archivo_gemini)

            elif nombre.endswith(".csv"):
                buffer_limpio = io.BytesIO(bytes_archivo)
                archivo_gemini = client.files.upload(
                    file=buffer_limpio,
                    config=types.UploadFileConfig(
                        mime_type="text/csv",
                        display_name="adjunto.csv",
                    ),
                )
                contenidos_gemini.append(archivo_gemini)

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=contenidos_gemini,
            config=config_gemini,
        )

        usage = getattr(response, "usage_metadata", None)
        tokens_in = (getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
        tokens_out = (getattr(usage, "candidates_token_count", 0) or 0) if usage else 0
        tokens_total = (getattr(usage, "total_token_count", 0) or (tokens_in + tokens_out)) if usage else 0

        print(f"--- TOKENS | IN: {tokens_in} | OUT: {tokens_out} | TOTAL: {tokens_total} ---")

        fuentes = []
        if modo_normalizado == "internet" and getattr(response, "candidates", None):
            grounding = getattr(response.candidates[0], "grounding_metadata", None)
            chunks = getattr(grounding, "grounding_chunks", None) or []
            vistas = set()
            for chunk in chunks:
                web = getattr(chunk, "web", None)
                url = getattr(web, "uri", None) if web else None
                titulo = getattr(web, "title", None) if web else None
                if url and url not in vistas:
                    vistas.add(url)
                    fuentes.append({"titulo": titulo or url, "url": url})

        respuesta_final = restaurar_respuesta(response.text or "", mapa_tokens)
        return {
            "respuesta": respuesta_final,
            "modo": modo_normalizado,
            "tokens": {
                "in": tokens_in,
                "out": tokens_out,
                "total": tokens_total,
            },
            "fuentes": fuentes,
            "documentos_usados": documentos_usados,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if archivo_gemini:
            try:
                client.files.delete(name=archivo_gemini.name)
            except Exception:
                pass
