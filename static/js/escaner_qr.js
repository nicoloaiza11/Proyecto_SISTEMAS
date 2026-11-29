/*
 * Escáner del código QR del comprobante (pantalla del operador).
 *
 * - Leer el QR solo abre la verificación del turno: el ingreso se registra
 *   después, con el botón «Registrar ingreso» (validado en el servidor).
 * - Carga html5-qrcode desde el CDN con verificación de integridad (SRI) y,
 *   si falla, desde una copia local opcional (static/vendor/html5-qrcode.min.js).
 * - Usa la cámara trasera por defecto y, si hay varias, permite elegir.
 * - Muestra mensajes claros en español; los detalles técnicos van a la consola.
 * - Detiene la cámara al salir de la pantalla, cambiar de aplicación o
 *   navegar a otra página, y lee un solo QR por vez.
 *
 * La configuración llega desde el template por atributos data-* del
 * contenedor #escaner-qr.
 */
(function () {
  'use strict';

  const raiz = document.getElementById('escaner-qr');
  if (!raiz) return;

  const cfg = {
    urlVerificacion: raiz.dataset.urlVerificacion,   // .../operador/ingreso/TOKEN/
    urlBuscar: raiz.dataset.urlBuscar,               // .../operador/escanear/
    libCdn: raiz.dataset.libCdn,
    libIntegridad: raiz.dataset.libIntegridad,
    libLocal: raiz.dataset.libLocal,
  };

  const el = {
    estado: document.getElementById('estado-camara'),
    iniciar: document.getElementById('btn-iniciar'),
    detener: document.getElementById('btn-detener'),
    selector: document.getElementById('selector-camara'),
    selectorCaja: document.getElementById('selector-camara-caja'),
    lector: 'lector-qr',
  };

  const MENSAJES = {
    inseguro: 'Para usar la cámara la página tiene que abrirse con una conexión segura (HTTPS). '
      + 'Mientras tanto, escriba el código del turno o escanee el QR con la cámara del celular.',
    denegado: 'Habilite la cámara en la configuración del navegador para este sitio.',
    sinCamara: 'Este dispositivo no tiene una cámara disponible.',
    ocupada: 'Cierre la otra aplicación que está utilizando la cámara e intente nuevamente.',
    inicio: 'No se pudo iniciar la cámara. Intente nuevamente.',
    sinLibreria: 'No se pudo cargar el lector de QR. Escriba el código del turno o escanee el QR con la cámara del celular.',
    noEsSoltat: 'El código leído no es un QR de comprobante SOLTAT.',
    buscando: 'Apunte la cámara al código QR del comprobante…',
    abriendo: 'Código leído. Abriendo el turno…',
    pausada: 'La cámara se detuvo al salir de la pantalla. Toque «Activar cámara» para seguir.',
  };

  let lector = null;          // instancia de Html5Qrcode
  let iniciando = false;      // evita dos inicios simultáneos
  let leido = false;          // ya se leyó un QR válido: no se procesan más lecturas
  let camaras = [];           // [{id, label}] (solo después de tener permiso)

  // ---------------------------------------------------------------------------
  // Utilidades (expuestas en window.SoltatEscaner para pruebas)
  // ---------------------------------------------------------------------------
  function mostrar(texto, tipo) {
    el.estado.textContent = texto || '';
    el.estado.className = 'small mt-2 ' + (tipo === 'error' ? 'text-danger' : 'text-muted');
  }

  /** Traduce un error de cámara (DOMException o texto de html5-qrcode) a un mensaje claro. */
  function mensajeError(error) {
    const texto = String((error && (error.name || '')) + ' ' + (error && error.message ? error.message : error));
    if (/NotAllowed|PermissionDenied|Permission denied|SecurityError/i.test(texto)) return MENSAJES.denegado;
    if (/NotFound|DevicesNotFound|OverconstrainedError|Requested device not found|no camera/i.test(texto)) return MENSAJES.sinCamara;
    if (/NotReadable|TrackStart|Could not start video source|in use/i.test(texto)) return MENSAJES.ocupada;
    return MENSAJES.inicio;
  }

  /** Devuelve la URL de verificación para un texto leído, o null si no es un QR de SOLTAT. */
  function destinoDe(texto) {
    const limpio = String(texto || '').trim();
    // El QR trae .../operador/ingreso/<token>/ : se usa solo el token, así funciona
    // aunque el QR se haya generado con otra dirección base.
    const token = /\/operador\/ingreso\/([0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12})\/?(?:[?#].*)?$/.exec(limpio);
    if (token) return cfg.urlVerificacion.replace('TOKEN', token[1].toLowerCase());
    if (/^SLT-\d{8}-[0-9A-Z]{4}$/i.test(limpio)) return cfg.urlBuscar + '?codigo=' + encodeURIComponent(limpio);
    return null;
  }

  const api = {
    navegar: (url) => window.location.assign(url),
    mensajeError,
    destinoDe,
    MENSAJES,
    estado: () => ({ leido, iniciando, activa: estaActiva(), camaras: camaras.slice() }),
  };
  window.SoltatEscaner = api;

  function estaActiva() {
    try { return !!(lector && lector.isScanning); } catch (e) { return false; }
  }

  function botones(activa) {
    el.iniciar.classList.toggle('d-none', activa);
    el.detener.classList.toggle('d-none', !activa);
    el.iniciar.disabled = iniciando;
  }

  // ---------------------------------------------------------------------------
  // Carga de la librería: CDN con integridad y, si falla, copia local
  // ---------------------------------------------------------------------------
  function cargarScript(src, integridad) {
    return new Promise((resolver, rechazar) => {
      const s = document.createElement('script');
      s.src = src;
      if (integridad) { s.integrity = integridad; s.crossOrigin = 'anonymous'; }
      s.onload = resolver;
      s.onerror = () => { s.remove(); rechazar(new Error('No se pudo cargar ' + src)); };
      document.head.appendChild(s);
    });
  }

  let cargaLibreria = null;
  function libreria() {
    if (window.Html5Qrcode) return Promise.resolve(window.Html5Qrcode);
    if (!cargaLibreria) {
      cargaLibreria = cargarScript(cfg.libCdn, cfg.libIntegridad)
        .catch((error) => {
          console.warn('[escáner QR] CDN no disponible, se intenta la copia local.', error);
          return cfg.libLocal ? cargarScript(cfg.libLocal) : Promise.reject(error);
        })
        .then(() => {
          if (!window.Html5Qrcode) throw new Error('html5-qrcode no quedó disponible');
          return window.Html5Qrcode;
        });
      cargaLibreria.catch(() => { cargaLibreria = null; });  // permite reintentar
    }
    return cargaLibreria;
  }

  // ---------------------------------------------------------------------------
  // Cámara
  // ---------------------------------------------------------------------------
  function esTrasera(label) {
    return /back|rear|trasera|environment|posterior|world/i.test(label || '');
  }

  async function listarCamaras(Html5Qrcode) {
    // Solo se llama con la cámara ya autorizada: no genera un nuevo pedido de permiso.
    try {
      camaras = (await Html5Qrcode.getCameras()) || [];
    } catch (error) {
      console.warn('[escáner QR] No se pudieron listar las cámaras.', error);
      camaras = [];
    }
    if (camaras.length <= 1) {
      el.selectorCaja.classList.add('d-none');
      return;
    }
    let actual = '';
    try { actual = (lector.getRunningTrackSettings() || {}).deviceId || ''; } catch (e) { /* sin dato */ }
    el.selector.innerHTML = '';
    camaras.forEach((c, i) => {
      const op = document.createElement('option');
      op.value = c.id;
      op.textContent = c.label || `Cámara ${i + 1}`;
      el.selector.appendChild(op);
    });
    const preferida = actual || (camaras.find((c) => esTrasera(c.label)) || camaras[camaras.length - 1]).id;
    el.selector.value = preferida;
    el.selectorCaja.classList.remove('d-none');
  }

  async function detener() {
    if (!lector) { botones(false); return; }
    try {
      if (estaActiva()) await lector.stop();   // apaga la cámara (libera la pista de video)
    } catch (error) {
      console.warn('[escáner QR] Error al detener la cámara.', error);
    }
    try { lector.clear(); } catch (e) { /* ya estaba limpio */ }
    botones(false);
  }

  /** Inicia la cámara. Sin `deviceId` usa la trasera (facingMode: environment). */
  async function iniciar(deviceId) {
    if (iniciando || leido) return;
    if (!window.isSecureContext) { mostrar(MENSAJES.inseguro, 'error'); return; }
    iniciando = true;
    botones(false);
    try {
      const Html5Qrcode = await libreria();
      await detener();
      lector = lector || new Html5Qrcode(el.lector, { verbose: false });
      const camara = deviceId ? { deviceId: { exact: deviceId } } : { facingMode: 'environment' };
      mostrar(MENSAJES.buscando);
      await lector.start(
        camara,
        {
          fps: 10,
          qrbox: (w, h) => {
            const lado = Math.max(160, Math.floor(Math.min(w, h) * 0.75));
            return { width: lado, height: lado };
          },
        },
        alLeer,
        () => {},   // cuadros sin QR: se ignoran
      );
      botones(true);
      if (!deviceId) await listarCamaras(Html5Qrcode);
    } catch (error) {
      console.error('[escáner QR] No se pudo iniciar la cámara.', error);
      const esLibreria = error && /html5-qrcode|No se pudo cargar/.test(String(error.message || error));
      mostrar(esLibreria ? MENSAJES.sinLibreria : mensajeError(error), 'error');
      await detener();
    } finally {
      iniciando = false;
      botones(estaActiva());
    }
  }

  /** Se llama en cada lectura. Solo la primera lectura válida redirige. */
  async function alLeer(texto) {
    if (leido) return;
    const destino = destinoDe(texto);
    if (!destino) { mostrar(MENSAJES.noEsSoltat, 'error'); return; }
    leido = true;                       // bloquea las lecturas siguientes de inmediato
    mostrar(MENSAJES.abriendo);
    await detener();
    api.navegar(destino);
  }
  // Para pruebas desde la consola del navegador.
  api.alLeer = alLeer;
  api.iniciar = iniciar;
  api.detener = detener;
  api.libreria = libreria;
  api.config = cfg;

  // ---------------------------------------------------------------------------
  // Eventos
  // ---------------------------------------------------------------------------
  el.iniciar.addEventListener('click', () => iniciar());
  el.detener.addEventListener('click', () => { detener(); mostrar(''); });
  el.selector.addEventListener('change', () => iniciar(el.selector.value));

  // Salir de la pantalla, cambiar de aplicación o navegar: se apaga la cámara.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden' && estaActiva()) {
      detener();
      mostrar(MENSAJES.pausada);
    }
  });
  window.addEventListener('pagehide', () => { detener(); });
  // Al volver con "atrás" (caché del navegador) la página reaparece sin cámara.
  window.addEventListener('pageshow', (evento) => {
    if (evento.persisted) { leido = false; botones(false); mostrar(''); }
  });

  // Aviso temprano si la página no es segura (sin pedir permisos).
  if (!window.isSecureContext) mostrar(MENSAJES.inseguro, 'error');
})();
