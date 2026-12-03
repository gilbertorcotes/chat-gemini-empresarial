import { useState, useRef, useEffect } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import './App.css';

const API_BASE = 'http://127.0.0.1:8000';

export default function App() {
  const [messages, setMessages] = useState([
    {
      role: 'bot',
      text: 'Hola. Puedo consultar la base de datos interna, tu **acervo documental local** o analizar cualquier **PDF** o **Excel** que adjuntes. Usa **📚 Acervo** para subir o re-indexar documentos y el botón derecho para alternar entre **100% Interno** y **Modelo 100% + Internet**.'
    }
  ]);
  const [input, setInput] = useState('');
  const [selectedFile, setSelectedFile] = useState(null);
  const [loading, setLoading] = useState(false);
  const [mode, setMode] = useState('interno'); // 'interno' | 'internet'
  const [lastTokens, setLastTokens] = useState({ in: 0, out: 0, total: 0 });
  const [sessionTokens, setSessionTokens] = useState({ in: 0, out: 0, total: 0 });

  // Estado del Acervo Documental (BD Vectorial Local)
  const [showAcervo, setShowAcervo] = useState(false);
  const [acervo, setAcervo] = useState({
    carpeta_disco: '',
    total_documentos: 0,
    total_chunks: 0,
    documentos: [],
  });
  const [acervoBusy, setAcervoBusy] = useState(false);
  const [acervoStatus, setAcervoStatus] = useState('');

  const fileInputRef = useRef(null);
  const acervoInputRef = useRef(null);
  const messagesEndRef = useRef(null);

  const fetchAcervo = async () => {
    try {
      const res = await fetch(`${API_BASE}/api/acervo`);
      if (res.ok) {
        const data = await res.json();
        setAcervo(data);
      }
    } catch {
      // Backend aún iniciando
    }
  };

  useEffect(() => {
    fetchAcervo();
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  const toggleMode = () => {
    setMode((prev) => (prev === 'interno' ? 'internet' : 'interno'));
  };

  const handleAcervoUpload = async (e) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    e.target.value = '';

    setAcervoBusy(true);
    setAcervoStatus('Indexando documentos en la base vectorial local...');
    try {
      const formData = new FormData();
      files.forEach((f) => formData.append('archivos', f));

      const res = await fetch(`${API_BASE}/api/acervo/subir`, {
        method: 'POST',
        body: formData,
      });
      const data = await res.json();
      if (res.ok) {
        setAcervo(data);
        const msgPartes = [`Guardados: ${data.guardados.length}`, `Indexados: ${data.resumen.indexados}`];
        if (data.rechazados?.length) msgPartes.push(`Rechazados: ${data.rechazados.join(', ')}`);
        if (data.resumen?.errores?.length) msgPartes.push(`Avisos: ${data.resumen.errores.join('; ')}`);
        setAcervoStatus(msgPartes.join(' · '));
      } else {
        setAcervoStatus(`Error al subir: ${data.detail}`);
      }
    } catch {
      setAcervoStatus('Error de conexión con el backend al subir al acervo.');
    } finally {
      setAcervoBusy(false);
    }
  };

  const handleReindex = async () => {
    setAcervoBusy(true);
    setAcervoStatus('Escaneando carpeta en disco y actualizando vectores...');
    try {
      const res = await fetch(`${API_BASE}/api/acervo/reindexar`, { method: 'POST' });
      const data = await res.json();
      if (res.ok) {
        setAcervo(data);
        const r = data.resumen;
        setAcervoStatus(
          `Sincronizado · Nuevos/Act: ${r.indexados} · Sin cambios: ${r.omitidos} · Eliminados: ${r.eliminados}` +
            (r.errores?.length ? ` · Avisos: ${r.errores.join('; ')}` : '')
        );
      } else {
        setAcervoStatus(`Error al re-indexar: ${data.detail}`);
      }
    } catch {
      setAcervoStatus('Error de conexión con el backend al re-indexar.');
    } finally {
      setAcervoBusy(false);
    }
  };

  const handleDeleteDoc = async (ruta) => {
    setAcervoBusy(true);
    setAcervoStatus(`Eliminando ${ruta}...`);
    try {
      const res = await fetch(`${API_BASE}/api/acervo?ruta=${encodeURIComponent(ruta)}`, {
        method: 'DELETE',
      });
      const data = await res.json();
      if (res.ok) {
        setAcervo(data);
        setAcervoStatus(`Documento eliminado: ${ruta}`);
      } else {
        setAcervoStatus(`No se pudo eliminar: ${data.detail}`);
      }
    } catch {
      setAcervoStatus('Error de conexión al eliminar documento.');
    } finally {
      setAcervoBusy(false);
    }
  };

  const handleFileChange = (e) => {
    const file = e.target.files[0];
    if (file) {
      setSelectedFile(file);
    }
  };

  const removeFile = () => {
    setSelectedFile(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const sendMessage = async (e) => {
    e.preventDefault();
    if ((!input.trim() && !selectedFile) || loading) return;

    const userText = input.trim() || 'Analiza el archivo adjunto.';
    const fileToSend = selectedFile;
    const currentMode = mode;

    setMessages((prev) => [
      ...prev,
      {
        role: 'user',
        text: userText,
        fileName: fileToSend ? fileToSend.name : null
      }
    ]);

    setInput('');
    removeFile();
    setLoading(true);

    try {
      const formData = new FormData();
      formData.append('mensaje', userText);
      formData.append('modo', currentMode);
      if (fileToSend) {
        formData.append('archivo', fileToSend);
      }

      const res = await fetch(`${API_BASE}/api/chat`, {
        method: 'POST',
        body: formData,
      });

      const data = await res.json();

      if (res.ok && data.tokens) {
        setLastTokens(data.tokens);
        setSessionTokens((prev) => ({
          in: prev.in + (data.tokens.in || 0),
          out: prev.out + (data.tokens.out || 0),
          total: prev.total + (data.tokens.total || 0),
        }));
      }

      setMessages((prev) => [
        ...prev,
        {
          role: 'bot',
          text: res.ok ? data.respuesta : `Error: ${data.detail}`,
          tokens: res.ok ? data.tokens : null,
          modo: res.ok ? data.modo : currentMode,
          fuentes: res.ok ? data.fuentes : [],
          documentosUsados: res.ok ? data.documentos_usados : [],
        }
      ]);
    } catch {
      setMessages((prev) => [
        ...prev,
        { role: 'bot', text: 'Error de conexión con el backend en Python. Asegúrate de que uvicorn esté corriendo en el puerto 8000.' }
      ]);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="chat-container">
      <header className="header">
        <div className="header-title">Chat Corporativo · Gemini</div>

        <div className="header-controls">
          <div className="token-indicators">
            <span
              className="token-badge token-in"
              title={`Último envío: ${lastTokens.in.toLocaleString()} tokens | Acumulado sesión: ${sessionTokens.in.toLocaleString()} tokens`}
            >
              ↑ Token In: <strong>{lastTokens.in.toLocaleString()}</strong>
            </span>
            <span
              className="token-badge token-out"
              title={`Última respuesta: ${lastTokens.out.toLocaleString()} tokens | Acumulado sesión: ${sessionTokens.out.toLocaleString()} tokens`}
            >
              ↓ Token Out: <strong>{lastTokens.out.toLocaleString()}</strong>
            </span>
          </div>

          <button
            type="button"
            onClick={() => {
              const next = !showAcervo;
              setShowAcervo(next);
              if (next) fetchAcervo();
            }}
            className={`acervo-btn ${showAcervo ? 'active' : ''}`}
            title="Administrar documentos locales en la base vectorial"
          >
            📚 Acervo ({acervo.total_documentos})
          </button>

          <button
            type="button"
            onClick={toggleMode}
            disabled={loading}
            className={`mode-toggle ${mode === 'internet' ? 'mode-internet' : 'mode-interno'}`}
            title={
              mode === 'interno'
                ? 'Modo activo: Contexto 100% Interno. Haz clic para cambiar a Modelo 100% + Internet.'
                : 'Modo activo: Modelo 100% con salida a internet. Haz clic para volver a Contexto 100% Interno.'
            }
          >
            {mode === 'interno' ? '🔒 100% Interno' : '🌐 Modelo 100% + Internet'}
          </button>
        </div>
      </header>

      {showAcervo && (
        <section className="acervo-panel">
          <div className="acervo-top">
            <div className="acervo-info">
              <strong>
                Base Vectorial Local · {acervo.total_documentos} doc(s) · {acervo.total_chunks} fragmentos
              </strong>
              <span className="acervo-path">
                Carpeta en disco: {acervo.carpeta_disco || 'backend/datos_servidor/acervo'}
              </span>
            </div>

            <div className="acervo-actions">
              <input
                type="file"
                ref={acervoInputRef}
                onChange={handleAcervoUpload}
                accept=".pdf,.docx,.xlsx,.xls,.csv,.txt,.md"
                multiple
                style={{ display: 'none' }}
              />
              <button
                type="button"
                className="acervo-action-btn"
                onClick={() => acervoInputRef.current.click()}
                disabled={acervoBusy}
              >
                + Subir al acervo
              </button>
              <button
                type="button"
                className="acervo-action-btn secondary"
                onClick={handleReindex}
                disabled={acervoBusy}
                title="Escanea archivos copiados o eliminados manualmente en la carpeta del disco"
              >
                🔄 Re-indexar carpeta
              </button>
            </div>
          </div>

          {acervoStatus && <div className="acervo-status">{acervoStatus}</div>}

          <div className="acervo-list">
            {acervo.documentos.length === 0 ? (
              <div className="acervo-empty">
                Aún no hay documentos en el acervo. Sube archivos aquí o cópialos directo en la carpeta del disco (.pdf, .docx, .xlsx, .csv, .txt, .md) y pulsa Re-indexar.
              </div>
            ) : (
              acervo.documentos.map((doc) => (
                <div key={doc.ruta} className="acervo-item">
                  <div className="acervo-item-main">
                    <span className="acervo-item-name">📄 {doc.ruta}</span>
                    <span className="acervo-item-meta">
                      {(doc.tamano_bytes / 1024).toFixed(1)} KB · {doc.num_chunks} fragmentos
                    </span>
                    <span className={`acervo-provider ${doc.proveedor_embedding}`}>
                      {doc.proveedor_embedding === 'gemini' ? 'Vector Gemini' : 'Vector Local'}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="acervo-delete-btn"
                    onClick={() => handleDeleteDoc(doc.ruta)}
                    disabled={acervoBusy}
                    title="Eliminar del disco y de la base vectorial"
                  >
                    🗑️
                  </button>
                </div>
              ))
            )}
          </div>
        </section>
      )}

      <div className="messages">
        {messages.map((msg, idx) => (
          <div key={idx} className={`msg ${msg.role}`}>
            {msg.fileName && (
              <div className="file-badge">📎 {msg.fileName}</div>
            )}
            {msg.role === 'bot' ? (
              <>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>
                  {msg.text}
                </ReactMarkdown>

                {msg.documentosUsados && msg.documentosUsados.length > 0 && (
                  <div className="sources-box">
                    <span className="sources-label">📚 Acervo:</span>
                    {msg.documentosUsados.map((d, dIdx) => (
                      <span key={dIdx} className="acervo-chip">
                        {d.nombre} · {d.ubicacion}
                      </span>
                    ))}
                  </div>
                )}

                {msg.fuentes && msg.fuentes.length > 0 && (
                  <div className="sources-box">
                    <span className="sources-label">Fuentes:</span>
                    {msg.fuentes.map((f, fIdx) => (
                      <a
                        key={fIdx}
                        href={f.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="source-link"
                      >
                        {f.titulo}
                      </a>
                    ))}
                  </div>
                )}

                {msg.tokens && (
                  <div className="msg-meta">
                    <span>{msg.modo === 'internet' ? '🌐 Internet' : '🔒 Interno'}</span>
                    <span>·</span>
                    <span>↑ {msg.tokens.in.toLocaleString()} in</span>
                    <span>·</span>
                    <span>↓ {msg.tokens.out.toLocaleString()} out</span>
                  </div>
                )}
              </>
            ) : (
              <div>{msg.text}</div>
            )}
          </div>
        ))}
        {loading && (
          <div className="msg bot">
            {mode === 'interno'
              ? 'Sanitizando datos internos y consultando a Gemini...'
              : 'Consultando a Gemini con salida a internet...'}
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {selectedFile && (
        <div className="file-preview">
          <span>📄 {selectedFile.name} ({(selectedFile.size / 1024).toFixed(1)} KB)</span>
          <button type="button" onClick={removeFile} className="remove-file">✕</button>
        </div>
      )}

      <form className="input-area" onSubmit={sendMessage}>
        <input
          type="file"
          ref={fileInputRef}
          onChange={handleFileChange}
          accept=".pdf,.xlsx,.xls,.csv"
          style={{ display: 'none' }}
        />

        <button
          type="button"
          className="attach-btn"
          onClick={() => fileInputRef.current.click()}
          disabled={loading}
          title="Adjuntar PDF o Excel"
        >
          📎
        </button>

        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={
            mode === 'interno'
              ? 'Consulta datos internos o adjunta un PDF/Excel...'
              : 'Pregunta cualquier tema (con acceso a internet) o adjunta un archivo...'
          }
          disabled={loading}
        />

        <button type="submit" disabled={loading || (!input.trim() && !selectedFile)}>
          Enviar
        </button>
      </form>
    </div>
  );
}
