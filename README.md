# Asistente Corporativo con Gemini (React + FastAPI)

Este proyecto implementa una aplicación web completa donde un **Frontend en React** se comunica con un **Backend en Python (FastAPI)** capaz de consultar bases de datos SQLite y archivos locales, anonimizar datos sensibles (PII como RFC y correos) y analizar archivos PDF/Excel adjuntos utilizando la API oficial de **Google Gemini**.

---

## Estructura del Proyecto

```text
chat-gemini-empresarial/
├── README.md
├── backend/
│   ├── .env.example          # Plantilla para tu API Key de Gemini
│   ├── requirements.txt      # Dependencias de Python
│   ├── init_data.py          # Script para generar datos de prueba (SQLite + TXT)
│   ├── main.py               # Servidor FastAPI + Sanitización + Gemini API
│   └── datos_servidor/       # Carpeta donde residen la BD y documentos internos
└── frontend/
    ├── index.html
    ├── package.json
    ├── vite.config.js
    └── src/
        ├── main.jsx
        ├── App.jsx           # Interfaz de chat con Markdown y subida de archivos
        └── App.css           # Estilos de la interfaz
```

---

## Requisitos Previos

* **Python 3.10+** instalado.
* **Node.js 18+** y `npm` instalados.
* Una **API Key de Google Gemini** (puedes obtenerla en [Google AI Studio](https://aistudio.google.com/)).

---

## Instalación y Ejecución (Paso a Paso)

Abre este proyecto en **Visual Studio Code** y utiliza dos terminales integradas (una para el Backend y otra para el Frontend).

### Paso 1: Configurar y arrancar el Backend (Python / FastAPI)

1. Abre una terminal y entra a la carpeta `backend`:
   ```bash
   cd backend
   ```

2. Crea y activa un entorno virtual:
   * **Windows:**
     ```bash
     python -m venv venv
     venv\Scripts\activate
     ```
   * **macOS / Linux:**
     ```bash
     python3 -m venv venv
     source venv/bin/activate
     ```

3. Instala las dependencias de Python:
   ```bash
   pip install -r requirements.txt
   ```

4. Configura tu API Key de Gemini:
   * Renombra el archivo `.env.example` a `.env` (o crea un archivo llamado `.env` dentro de `backend/`).
   * Coloca tu clave real:
     ```env
     GEMINI_API_KEY="AIzaSyTuClaveSecretaAqui"
     ```

5. Genera la base de datos y los archivos locales de prueba:
   ```bash
   python init_data.py
   ```

6. Inicia el servidor backend:
   ```bash
   uvicorn main:app --reload
   ```
   El backend quedará corriendo en `http://127.0.0.1:8000`.

---

### Paso 2: Configurar y arrancar el Frontend (React / Vite)

1. Abre una **segunda terminal** en VS Code y entra a la carpeta `frontend`:
   ```bash
   cd frontend
   ```

2. Instala las dependencias de Node.js:
   ```bash
   npm install
   ```

3. Inicia el servidor de desarrollo de React:
   ```bash
   npm run dev
   ```
   El frontend quedará disponible en `http://localhost:5173`.

---

## Cómo Probarlo

1. Abre `http://localhost:5173` en tu navegador.
2. Haz preguntas sobre los datos internos, por ejemplo:
   * *"¿Qué clientes califican para el 10% de descuento según las políticas y cuál es su RFC?"*
   * *"¿Quién tiene pagos vencidos y cuánto recargo le corresponde?"*
3. Observa en la terminal del **Backend** cómo los RFC y correos viajan enmascarados (`[RFC_1]`, `[EMAIL_1]`) hacia Gemini y se restauran al mostrarse en tu pantalla.
4. Usa el botón **📎** en el chat para adjuntar cualquier **PDF** o **Excel (.xlsx)**; el backend eliminará metadatos ocultos y columnas sensibles antes de enviarlo a Gemini.
