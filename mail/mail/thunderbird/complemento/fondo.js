"use strict";
/* global crearOrdenes */
/*
 * El fondo del complemento: abre el puerto de native messaging con el host de Python y atiende sus pedidos con las
 * órdenes de `ordenes.js` (CONTRATO §7.2).
 *
 * - Thunderbird arranca el host al llamar a `runtime.connectNative`. Mientras el puerto está abierto, el fondo (no
 *   persistente en manifest v3) no se suspende: `ext-backgroundPage.js` lo exime por `hasActiveNativeAppPorts`.
 * - Si el puerto se cae (el host no está registrado todavía, o se cerró), se reintenta a 1, 5 y 15 s, y después
 *   una vez por minuto con `alarms`, que despierta al fondo aunque esté suspendido.
 * - Un pedido de más de 1 MB llega partido en trozos `{id, trozo, fin}`: se juntan antes de atenderlo.
 * - La respuesta vuelve por el puerto que trajo el pedido, y solo si ese puerto sigue conectado. Si se cayó mientras
 *   Thunderbird trabajaba, la respuesta se descarta: el host nuevo numera sus pedidos desde 1 y una respuesta vieja
 *   completaría uno suyo con el mismo id. Los trozos también son de su puerto.
 */

const NOMBRE_HOST = "mail.thunderbird.puente";
const REINTENTOS = [1000, 5000, 15000];

function crearPuente(messenger, ordenes, reloj) {
  const programar = (reloj && reloj.setTimeout) || setTimeout;
  let puerto = null;
  let intento = 0;
  const trozos = new WeakMap();      // puerto -> Map(id -> texto juntado)
  const caidos = new WeakSet();      // los puertos que ya se desconectaron

  async function atender(pedido) {
    const { id, orden, args } = pedido;
    const f = Object.prototype.hasOwnProperty.call(ordenes, orden) ? ordenes[orden] : null;
    if (!f) {
      return { id, ok: false, tipo: "OrdenDesconocida", error: `orden desconocida: ${orden}` };
    }
    try {
      return { id, ok: true, resultado: await f(args || {}) };
    } catch (e) {
      return { id, ok: false, tipo: (e && e.name) || "Error", error: String((e && e.message) || e) };
    }
  }

  async function recibir(m, origen) {
    const via = origen === undefined ? puerto : origen;
    let pedido = m;
    if (m && m.tipo === "hola") {
      if (via && via === puerto) {
        intento = 0;          // el host contestó: la conexión está viva y los reintentos vuelven a empezar
      }
      return null;
    }
    if (m && m.trozo !== undefined) {
      if (!via || caidos.has(via)) {
        return null;
      }
      let mapa = trozos.get(via);
      if (!mapa) {
        mapa = new Map();
        trozos.set(via, mapa);
      }
      const junto = (mapa.get(m.id) || "") + m.trozo;
      if (!m.fin) {
        mapa.set(m.id, junto);
        return null;
      }
      mapa.delete(m.id);
      try {
        pedido = Object.assign({ id: m.id }, JSON.parse(junto));
      } catch (e) {
        pedido = null;        // trozos que no forman un pedido (le falta el comienzo): se contesta el error
      }
    }
    const r = pedido
      ? await atender(pedido)
      : { id: m.id, ok: false, tipo: "Protocolo", error: "pedido partido incompleto o ilegible" };
    if (via && via === puerto && !caidos.has(via)) {
      via.postMessage(r);
    }
    return r;
  }

  function reintentar() {
    if (intento < REINTENTOS.length) {
      programar(conectar, REINTENTOS[intento++]);
    }
    // después de los reintentos rápidos queda la alarma de cada minuto
  }

  function conectar() {
    if (puerto) {
      return puerto;
    }
    try {
      puerto = messenger.runtime.connectNative(NOMBRE_HOST);
    } catch (e) {
      puerto = null;
      reintentar();
      return null;
    }
    const este = puerto;
    puerto.onMessage.addListener(m => {
      recibir(m, este);
    });
    puerto.onDisconnect.addListener(() => {
      caidos.add(este);
      trozos.delete(este);
      if (puerto === este) {
        puerto = null;
        reintentar();
      }
    });
    puerto.postMessage({ tipo: "hola", complemento: messenger.runtime.getManifest().version });
    return puerto;
  }

  return {
    conectar,
    recibir,
    atender,
    estado: () => ({ conectado: !!puerto, trozos: puerto && trozos.has(puerto) ? trozos.get(puerto).size : 0 }),
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { crearPuente, NOMBRE_HOST };
} else {
  const puente = crearPuente(messenger, crearOrdenes(messenger));
  // Los oyentes no devuelven nada: lo que devuelve un oyente se clona hacia Thunderbird y un puerto no se clona.
  const conectar = () => {
    puente.conectar();
  };
  messenger.runtime.onStartup.addListener(conectar);
  messenger.runtime.onInstalled.addListener(conectar);
  messenger.alarms.onAlarm.addListener(conectar);
  messenger.alarms.create("puente-mail", { periodInMinutes: 1 });
  conectar();
}
