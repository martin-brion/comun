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
 */

const NOMBRE_HOST = "mail.thunderbird.puente";
const REINTENTOS = [1000, 5000, 15000];

function crearPuente(messenger, ordenes, reloj) {
  const programar = (reloj && reloj.setTimeout) || setTimeout;
  let puerto = null;
  let intento = 0;
  const trozos = new Map();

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

  async function recibir(m) {
    let pedido = m;
    if (m && m.tipo === "hola") {
      intento = 0;            // el host contestó: la conexión está viva y los reintentos vuelven a empezar
      return null;
    }
    if (m && m.trozo !== undefined) {
      const junto = (trozos.get(m.id) || "") + m.trozo;
      if (!m.fin) {
        trozos.set(m.id, junto);
        return null;
      }
      trozos.delete(m.id);
      pedido = Object.assign({ id: m.id }, JSON.parse(junto));
    }
    const r = await atender(pedido);
    if (puerto) {
      puerto.postMessage(r);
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
    puerto.onMessage.addListener(recibir);
    puerto.onDisconnect.addListener(() => {
      if (puerto === este) {
        puerto = null;
        trozos.clear();
        reintentar();
      }
    });
    puerto.postMessage({ tipo: "hola", complemento: messenger.runtime.getManifest().version });
    return puerto;
  }

  return { conectar, recibir, atender, estado: () => ({ conectado: !!puerto, trozos: trozos.size }) };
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
