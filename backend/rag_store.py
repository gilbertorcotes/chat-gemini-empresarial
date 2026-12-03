from contextlib import contextmanager
import hashlib
import os
import re
import sqlite3
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd
from google.genai import types
from pypdf import PdfReader

SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx", ".xlsx", ".xls", ".csv"}
SENSITIVE_COLUMNS = {"rfc", "curp", "salario", "cuenta_clabe", "telefono", "correo", "email"}
EMBEDDING_DIM = 768
GEMINI_EMBEDDING_MODEL = "gemini-embedding-001"


def _normalizar_texto_busqueda(texto: str) -> list[str]:
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]{2,}", texto)


def _embedding_local_offline(texto: str, dim: int = EMBEDDING_DIM) -> np.ndarray:
    """Embedding 100% local (sin API) usando hashing de palabras y n-gramas de caracteres."""
    vec = np.zeros(dim, dtype=np.float32)
    palabras = _normalizar_texto_busqueda(texto)
    if not palabras:
        return vec

    for palabra in palabras:
        h = int.from_bytes(hashlib.blake2b(palabra.encode("utf-8"), digest_size=8).digest(), "little")
        idx = h % dim
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += sign * 2.0

        # Sub-palabras (tri-gramas) para tolerar plurales y conjugaciones en español
        if len(palabra) >= 4:
            padded = f"^{palabra}$"
            for i in range(len(padded) - 2):
                gram = padded[i : i + 3]
                hg = int.from_bytes(hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest(), "little")
                idx_g = hg % dim
                sign_g = 1.0 if ((hg >> 16) & 1) == 0 else -1.0
                vec[idx_g] += sign_g * 0.5

    norma = float(np.linalg.norm(vec))
    if norma > 0:
        vec /= norma
    return vec


def _dividir_en_chunks(texto: str, max_chars: int = 900, solapamiento: int = 150) -> list[str]:
    texto = re.sub(r"\r\n?", "\n", texto).strip()
    if not texto:
        return []
    if len(texto) <= max_chars:
        return [texto]

    chunks = []
    inicio = 0
    total = len(texto)
    while inicio < total:
        fin = min(inicio + max_chars, total)
        if fin < total:
            corte_salto = texto.rfind("\n", inicio + max_chars // 2, fin)
            corte_espacio = texto.rfind(" ", inicio + max_chars // 2, fin)
            corte = corte_salto if corte_salto != -1 else corte_espacio
            if corte != -1 and corte > inicio:
                fin = corte
        bloque = texto[inicio:fin].strip()
        if bloque:
            chunks.append(bloque)
        if fin >= total:
            break
        inicio = max(fin - solapamiento, inicio + 1)
    return chunks


def _leer_txt(ruta: Path) -> list[tuple[str, str]]:
    for encoding in ("utf-8", "latin-1"):
        try:
            contenido = ruta.read_text(encoding=encoding)
            return [("Documento completo", contenido)]
        except UnicodeDecodeError:
            continue
    return []


def _leer_pdf(ruta: Path) -> list[tuple[str, str]]:
    secciones = []
    reader = PdfReader(str(ruta))
    for i, page in enumerate(reader.pages, start=1):
        texto = (page.extract_text() or "").strip()
        if texto:
            secciones.append((f"Pág. {i}", texto))
    return secciones


def _leer_docx(ruta: Path) -> list[tuple[str, str]]:
    """Extrae párrafos y tablas de archivos .docx usando solo la librería estándar de Python."""
    partes = []
    with zipfile.ZipFile(ruta, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            return []
        xml_bytes = zf.read("word/document.xml")

    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    body = root.find("w:body", ns)
    if body is None:
        return []

    for elem in body:
        tag = elem.tag.split("}")[-1]
        if tag == "p":
            textos = [t.text for t in elem.findall(".//w:t", ns) if t.text]
            linea = "".join(textos).strip()
            if linea:
                partes.append(linea)
        elif tag == "tbl":
            filas = []
            for tr in elem.findall(".//w:tr", ns):
                celdas = []
                for tc in tr.findall(".//w:tc", ns):
                    t_celda = "".join(t.text for t in tc.findall(".//w:t", ns) if t.text).strip()
                    celdas.append(t_celda)
                if any(celdas):
                    filas.append(" | ".join(celdas))
            if filas:
                partes.append("\n".join(filas))

    texto_final = "\n".join(partes).strip()
    return [("Documento Word", texto_final)] if texto_final else []


def _leer_tabular(ruta: Path) -> list[tuple[str, str]]:
    ext = ruta.suffix.lower()
    secciones = []
    if ext == ".csv":
        df = pd.read_csv(ruta)
        hojas = {"CSV": df}
    else:
        hojas = pd.read_excel(ruta, sheet_name=None)

    for nombre_hoja, df in hojas.items():
        if df is None or df.empty:
            continue
        cols_a_borrar = [c for c in df.columns if str(c).strip().lower() in SENSITIVE_COLUMNS]
        df_limpio = df.drop(columns=cols_a_borrar, errors="ignore")
        if df_limpio.empty:
            continue
        texto_tabla = df_limpio.to_markdown(index=False)
        secciones.append((f"Hoja: {nombre_hoja}", texto_tabla))
    return secciones


def extraer_fragmentos_archivo(ruta: Path) -> list[tuple[str, str]]:
    ext = ruta.suffix.lower()
    if ext in {".txt", ".md"}:
        secciones = _leer_txt(ruta)
    elif ext == ".pdf":
        secciones = _leer_pdf(ruta)
    elif ext == ".docx":
        secciones = _leer_docx(ruta)
    elif ext in {".xlsx", ".xls", ".csv"}:
        secciones = _leer_tabular(ruta)
    else:
        return []

    fragmentos = []
    for ubicacion, texto in secciones:
        chunks = _dividir_en_chunks(texto)
        total_chunks = len(chunks)
        for idx, chunk in enumerate(chunks, start=1):
            etiqueta = ubicacion if total_chunks == 1 else f"{ubicacion} (parte {idx}/{total_chunks})"
            fragmentos.append((etiqueta, chunk))
    return fragmentos


class LocalVectorStore:
    """Base de datos vectorial 100% local (SQLite + NumPy) sincronizada con una carpeta en disco."""

    def __init__(
        self,
        carpeta_acervo: str | Path,
        ruta_db: str | Path,
        genai_client=None,
        sanitizador: Optional[Callable[[str], tuple[str, dict]]] = None,
    ):
        self.carpeta_acervo = Path(carpeta_acervo).resolve()
        self.ruta_db = Path(ruta_db).resolve()
        self.client = genai_client
        self.sanitizador = sanitizador

        self.carpeta_acervo.mkdir(parents=True, exist_ok=True)
        self.ruta_db.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _conectar(self):
        conn = sqlite3.connect(str(self.ruta_db))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conectar() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documentos (
                    ruta TEXT PRIMARY KEY,
                    nombre TEXT NOT NULL,
                    hash_sha256 TEXT NOT NULL,
                    tamano_bytes INTEGER NOT NULL,
                    num_chunks INTEGER NOT NULL,
                    proveedor_embedding TEXT NOT NULL,
                    actualizado_en TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS fragmentos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ruta_doc TEXT NOT NULL,
                    nombre_doc TEXT NOT NULL,
                    ubicacion TEXT NOT NULL,
                    contenido TEXT NOT NULL,
                    vector BLOB NOT NULL,
                    dim INTEGER NOT NULL,
                    proveedor_embedding TEXT NOT NULL,
                    FOREIGN KEY (ruta_doc) REFERENCES documentos(ruta) ON DELETE CASCADE
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_fragmentos_ruta ON fragmentos(ruta_doc)")

    @staticmethod
    def _hash_archivo(ruta: Path) -> str:
        sha = hashlib.sha256()
        with open(ruta, "rb") as f:
            for bloque in iter(lambda: f.read(65536), b""):
                sha.update(bloque)
        return sha.hexdigest()

    def _generar_embeddings(self, textos: list[str], task_type: str) -> tuple[list[np.ndarray], str]:
        """Intenta embeddings semánticos de Gemini (tier gratuito); si falla, usa embedding local offline."""
        textos_seguros = []
        for t in textos:
            if self.sanitizador:
                t_seguro, _ = self.sanitizador(t)
                textos_seguros.append(t_seguro)
            else:
                textos_seguros.append(t)

        if self.client is not None and textos_seguros:
            try:
                vectores: list[np.ndarray] = []
                # Procesar en lotes de 20 para evitar límites de tamaño por petición
                for i in range(0, len(textos_seguros), 20):
                    lote = textos_seguros[i : i + 20]
                    res = self.client.models.embed_content(
                        model=GEMINI_EMBEDDING_MODEL,
                        contents=lote,
                        config=types.EmbedContentConfig(
                            task_type=task_type,
                            output_dimensionality=EMBEDDING_DIM,
                        ),
                    )
                    for emb in res.embeddings:
                        arr = np.array(emb.values, dtype=np.float32)
                        norma = float(np.linalg.norm(arr))
                        if norma > 0:
                            arr /= norma
                        vectores.append(arr)
                if len(vectores) == len(textos_seguros):
                    return vectores, "gemini"
            except Exception as e:
                print(f"[ACERvo] Embeddings Gemini no disponibles ({e}); usando vectorización 100% local.")

        return [_embedding_local_offline(t) for t in textos_seguros], "local"

    def _generar_embedding_consulta(self, consulta: str, proveedor_objetivo: str) -> np.ndarray:
        if proveedor_objetivo == "gemini" and self.client is not None:
            try:
                consulta_segura = self.sanitizador(consulta)[0] if self.sanitizador else consulta
                res = self.client.models.embed_content(
                    model=GEMINI_EMBEDDING_MODEL,
                    contents=consulta_segura,
                    config=types.EmbedContentConfig(
                        task_type="RETRIEVAL_QUERY",
                        output_dimensionality=EMBEDDING_DIM,
                    ),
                )
                arr = np.array(res.embeddings[0].values, dtype=np.float32)
                norma = float(np.linalg.norm(arr))
                if norma > 0:
                    arr /= norma
                return arr
            except Exception as e:
                print(f"[ACERvo] Error al vectorizar consulta con Gemini ({e}); se usará puntuación léxica.")
                return np.zeros(EMBEDDING_DIM, dtype=np.float32)
        return _embedding_local_offline(consulta)

    def sincronizar_carpeta(self, forzar: bool = False) -> dict:
        """Escanea la carpeta en disco, indexa nuevos/modificados y elimina los borrados."""
        archivos_en_disco: dict[str, Path] = {}
        for ruta in sorted(self.carpeta_acervo.rglob("*")):
            if ruta.is_file() and ruta.suffix.lower() in SUPPORTED_EXTENSIONS:
                relativa = str(ruta.relative_to(self.carpeta_acervo)).replace("\\", "/")
                archivos_en_disco[relativa] = ruta

        indexados = 0
        omitidos = 0
        eliminados = 0
        errores = []

        with self._conectar() as conn:
            existentes = {
                row["ruta"]: row["hash_sha256"]
                for row in conn.execute("SELECT ruta, hash_sha256 FROM documentos").fetchall()
            }

            # 1. Eliminar registros cuyos archivos ya no existen en disco
            for ruta_vieja in list(existentes.keys()):
                if ruta_vieja not in archivos_en_disco:
                    conn.execute("DELETE FROM fragmentos WHERE ruta_doc = ?", (ruta_vieja,))
                    conn.execute("DELETE FROM documentos WHERE ruta = ?", (ruta_vieja,))
                    eliminados += 1

            # 2. Indexar archivos nuevos o modificados
            for relativa, path_abs in archivos_en_disco.items():
                try:
                    file_hash = self._hash_archivo(path_abs)
                    if not forzar and existentes.get(relativa) == file_hash:
                        omitidos += 1
                        continue

                    fragmentos = extraer_fragmentos_archivo(path_abs)
                    conn.execute("DELETE FROM fragmentos WHERE ruta_doc = ?", (relativa,))
                    conn.execute("DELETE FROM documentos WHERE ruta = ?", (relativa,))

                    if not fragmentos:
                        errores.append(f"{relativa}: sin texto extraíble")
                        continue

                    textos_chunks = [contenido for _, contenido in fragmentos]
                    vectores, proveedor = self._generar_embeddings(textos_chunks, task_type="RETRIEVAL_DOCUMENT")

                    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    conn.execute(
                        """
                        INSERT INTO documentos (ruta, nombre, hash_sha256, tamano_bytes, num_chunks, proveedor_embedding, actualizado_en)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            relativa,
                            path_abs.name,
                            file_hash,
                            path_abs.stat().st_size,
                            len(fragmentos),
                            proveedor,
                            ahora,
                        ),
                    )

                    filas_fragmentos = [
                        (
                            relativa,
                            path_abs.name,
                            ubicacion,
                            contenido,
                            vec.astype(np.float32).tobytes(),
                            int(vec.shape[0]),
                            proveedor,
                        )
                        for (ubicacion, contenido), vec in zip(fragmentos, vectores)
                    ]
                    conn.executemany(
                        """
                        INSERT INTO fragmentos (ruta_doc, nombre_doc, ubicacion, contenido, vector, dim, proveedor_embedding)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        filas_fragmentos,
                    )
                    indexados += 1
                except Exception as e:
                    errores.append(f"{relativa}: {e}")

        return {
            "indexados": indexados,
            "omitidos": omitidos,
            "eliminados": eliminados,
            "errores": errores,
            "total_documentos": len(self.listar_documentos()),
        }

    def listar_documentos(self) -> list[dict]:
        with self._conectar() as conn:
            filas = conn.execute(
                """
                SELECT ruta, nombre, tamano_bytes, num_chunks, proveedor_embedding, actualizado_en
                FROM documentos
                ORDER BY actualizado_en DESC, nombre ASC
                """
            ).fetchall()
        return [dict(f) for f in filas]

    def eliminar_documento(self, ruta_relativa: str) -> bool:
        ruta_limpia = ruta_relativa.replace("\\", "/").lstrip("/")
        destino = (self.carpeta_acervo / ruta_limpia).resolve()
        if not destino.is_relative_to(self.carpeta_acervo):
            raise ValueError("Ruta inválida fuera de la carpeta del acervo.")

        borrado_disco = False
        if destino.exists() and destino.is_file():
            destino.unlink()
            borrado_disco = True

        with self._conectar() as conn:
            conn.execute("DELETE FROM fragmentos WHERE ruta_doc = ?", (ruta_limpia,))
            cur = conn.execute("DELETE FROM documentos WHERE ruta = ?", (ruta_limpia,))
            borrado_db = cur.rowcount > 0

        return borrado_disco or borrado_db

    def buscar(self, consulta: str, top_k: int = 5, umbral_minimo: float = 0.15) -> list[dict]:
        with self._conectar() as conn:
            filas = conn.execute(
                "SELECT ruta_doc, nombre_doc, ubicacion, contenido, vector, dim, proveedor_embedding FROM fragmentos"
            ).fetchall()

        if not filas:
            return []

        tokens_consulta = set(_normalizar_texto_busqueda(consulta))
        proveedores_presentes = {row["proveedor_embedding"] for row in filas}
        vectores_consulta: dict[str, np.ndarray] = {}
        for prov in proveedores_presentes:
            vectores_consulta[prov] = self._generar_embedding_consulta(consulta, prov)

        resultados = []
        for row in filas:
            prov = row["proveedor_embedding"]
            vec_doc = np.frombuffer(row["vector"], dtype=np.float32)
            vec_q = vectores_consulta[prov]

            if vec_doc.shape == vec_q.shape and np.any(vec_q):
                sim_vector = float(np.dot(vec_doc, vec_q))
            else:
                sim_vector = 0.0

            # Refuerzo léxico ligero para coincidencias exactas de términos, códigos o nombres
            if tokens_consulta:
                tokens_doc = set(_normalizar_texto_busqueda(f"{row['nombre_doc']} {row['contenido']}"))
                coincidencia_lexica = len(tokens_consulta & tokens_doc) / len(tokens_consulta)
            else:
                coincidencia_lexica = 0.0

            score = sim_vector + (0.20 * coincidencia_lexica)
            if score >= umbral_minimo:
                resultados.append(
                    {
                        "ruta_doc": row["ruta_doc"],
                        "nombre_doc": row["nombre_doc"],
                        "ubicacion": row["ubicacion"],
                        "contenido": row["contenido"],
                        "score": round(score, 4),
                    }
                )

        resultados.sort(key=lambda r: r["score"], reverse=True)
        return resultados[:top_k]
