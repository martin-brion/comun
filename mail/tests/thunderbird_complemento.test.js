"use strict";
/*
 * El JavaScript del complemento de Thunderbird contra un `messenger` simulado, en Node (sin Thunderbird).
 * Lo corre test_thunderbird_complemento.py; solo, `node tests/thunderbird_complemento.test.js`. Datos inventados.
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const DIR = path.join(__dirname, "..", "mail", "thunderbird", "complemento");
const FUENTE_ORDENES = fs.readFileSync(path.join(DIR, "ordenes.js"), "utf8");
const FUENTE_FONDO = fs.readFileSync(path.join(DIR, "fondo.js"), "utf8");

function evento() {
  const oyentes = [];
  return { addListener: f => oyentes.push(f), oyentes, disparar: (...a) => oyentes.map(f => f(...a)) };
}

function cabeceraApi(id, extra) {
  return Object.assign({
    id,
    date: new Date(Date.UTC(2026, 10, 20 + id, 13, 0)),
    author: "Ana Prueba <ana@ejemplo.test>",
    subject: `Asunto ${id}`,
    recipients: ["Persona Prueba <persona@ejemplo.test>"],
    ccList: [],
    bccList: [],
    read: id % 2 === 0,
    flagged: false,
    headerMessageId: `m${id}@ejemplo.test`,
    folder: { id: "account1://Inbox", accountId: "account1", name: "Bandeja de entrada", path: "/Inbox",
      specialUse: ["inbox"], isRoot: false },
    size: 100,
    external: false,
  }, extra || {});
}

// Todas las llamadas a la API de todas las pruebas: con MAIL_TB_LLAMADAS, se escriben en ese archivo para que
// test_thunderbird_esquemas.py compruebe sus argumentos contra los esquemas de Thunderbird.
const TODAS = [];

// Un Thunderbird mínimo: guarda cada llamada para que las pruebas vean qué se pidió.
function crearMessenger() {
  const llamadas = [];
  const anotar = (nombre, f) => async (...args) => {
    llamadas.push([nombre, args]);
    TODAS.push([nombre, args]);
    return f(...args);
  };
  const mensajes = new Map([1, 2, 3, 4, 5].map(i => [i, cabeceraApi(i)]));
  const listas = new Map();
  let siguiente = 100;
  function pagina(todos, tam = 2) {
    const id = `lista${listas.size + 1}`;
    listas.set(id, todos.slice(tam));
    return { id: todos.length > tam ? id : null, messages: todos.slice(0, tam) };
  }
  const redacciones = new Map();
  const m = {
    llamadas,
    mensajes,
    runtime: {
      getManifest: () => ({ version: "0.1.0" }),
      getBrowserInfo: anotar("runtime.getBrowserInfo", () => ({ version: "161.0" })),
      onStartup: evento(),
      onInstalled: evento(),
      connectNative: null,
    },
    alarms: { create: (...a) => llamadas.push(["alarms.create", a]), onAlarm: evento() },
    accounts: {
      list: anotar("accounts.list", () => [{
        id: "account1", name: "persona@ejemplo.test", type: "pop3",
        rootFolder: { id: "account1://", accountId: "account1", name: "Root", path: "/", isRoot: true },
        identities: [{ id: "id1", email: "persona@ejemplo.test", name: "Persona Prueba", accountId: "account1",
          signature: "<b>P</b>", signatureIsPlainText: false, composeHtml: true }],
      }]),
      getDefault: anotar("accounts.getDefault", () => ({ id: "account1" })),
      get: anotar("accounts.get", id => (id === "account1" ? {
        id, rootFolder: { id: "account1://", accountId: id, name: "Root", path: "/", isRoot: true } } : null)),
    },
    folders: {
      getSubFolders: anotar("folders.getSubFolders", () => [
        { id: "account1://Inbox", accountId: "account1", name: "Bandeja de entrada", path: "/Inbox",
          specialUse: ["inbox"], subFolders: [{ id: "account1://Inbox/Sub", accountId: "account1", name: "Sub",
            path: "/Inbox/Sub", specialUse: [], subFolders: [] }] },
        { id: "account1://Trash", accountId: "account1", name: "Papelera", path: "/Trash", specialUse: ["trash"],
          subFolders: [] },
      ]),
      getFolderInfo: anotar("folders.getFolderInfo", id => ({ totalMessageCount: id.length, unreadMessageCount: 1 })),
      create: anotar("folders.create", (padre, nombre) => ({ id: `${padre}/${nombre}`, accountId: "account1",
        name: nombre, path: `/${nombre}`, specialUse: [] })),
    },
    messages: {
      list: anotar("messages.list", () => pagina([5, 4, 3, 2, 1].map(i => mensajes.get(i)))),
      query: anotar("messages.query", q => {
        let todos = [...mensajes.values()].filter(x => !q.folderId || x.folder.id === q.folderId);
        if (q.read === false) {
          todos = todos.filter(x => !x.read);
        }
        if (q.headerMessageId) {
          todos = todos.filter(x => x.headerMessageId === q.headerMessageId);
        }
        return pagina(todos);
      }),
      continueList: anotar("messages.continueList", id => pagina(listas.get(id))),
      abortList: anotar("messages.abortList", () => undefined),
      get: anotar("messages.get", id => {
        if (!mensajes.has(id)) {
          throw new Error(`Message not found: ${id}.`);
        }
        return mensajes.get(id);
      }),
      getHeaders: anotar("messages.getHeaders", id => {
        if (id === 3) {
          throw new Error("no se pudo leer");
        }
        return { Subject: [`Re: Asunto ${id}`], "Message-ID": [`<m${id}@ejemplo.test>`],
          "In-Reply-To": ["<m0@ejemplo.test>"] };
      }),
      listInlineTextParts: anotar("messages.listInlineTextParts", id => (id === 2
        ? [{ contentType: "text/html", content: "<p>solo html</p>" }]
        : [{ contentType: "text/plain", content: "texto plano" }, { contentType: "text/html", content: "<p>x</p>" }])),
      listAttachments: anotar("messages.listAttachments", id => {
        if (id === 4) {
          throw new Error("ilegible");
        }
        return [{ name: "a.pdf", partName: "1.2", contentType: "application/pdf", size: 3,
          contentDisposition: "attachment" }];
      }),
      getRaw: anotar("messages.getRaw", () => "Subject: x\r\n\r\nÿ\u0000binario"),
      getAttachmentFile: anotar("messages.getAttachmentFile", () => new File([new Uint8Array([0, 1, 254, 255])],
        "a.pdf")),
      update: anotar("messages.update", (id, cambios) => {
        if ("read" in cambios) {
          mensajes.get(id).read = cambios.read;
        }
      }),
      move: anotar("messages.move", (ids, folderId) => {
        for (const id of ids) {
          const viejo = mensajes.get(id);
          mensajes.delete(id);
          const nuevo = siguiente++;
          mensajes.set(nuevo, Object.assign({}, viejo, { id: nuevo, folder: Object.assign({}, viejo.folder,
            { id: folderId }) }));
        }
      }),
      import: anotar("messages.import", async (archivo, folderId, props) => {
        const id = siguiente++;
        const texto = Buffer.from(await archivo.arrayBuffer()).toString("latin1");
        mensajes.set(id, cabeceraApi(id, { subject: texto, folder: { id: folderId, accountId: "account1",
          name: "Borradores", path: "/Drafts", specialUse: ["drafts"] } }));
        return mensajes.get(id);
      }),
    },
    messengerUtilities: {
      convertToPlainText: anotar("messengerUtilities.convertToPlainText", h => h.replace(/<[^>]+>/g, "")),
    },
    compose: {
      beginNew: anotar("compose.beginNew", () => {
        const tab = { id: 50 + redacciones.size, windowId: 90 + redacciones.size };
        redacciones.set(tab.id, { type: "new", subject: "", to: [], body: "<html><body>FIRMA</body></html>" });
        return tab;
      }),
      beginReply: anotar("compose.beginReply", id => {
        const tab = { id: 60, windowId: 96 };
        redacciones.set(tab.id, { type: "reply", subject: "Re: x", to: "Ana <ana@ejemplo.test>",
          relatedMessageId: id, body: "<html><body>CITA</body></html>" });
        return tab;
      }),
      beginForward: anotar("compose.beginForward", id => {
        const tab = { id: 61, windowId: 97 };
        redacciones.set(tab.id, { type: "forward", subject: "Fwd: x", relatedMessageId: id, body: "" });
        return tab;
      }),
      getComposeDetails: anotar("compose.getComposeDetails", tabId => redacciones.get(tabId)),
      setComposeDetails: anotar("compose.setComposeDetails", (tabId, d) => Object.assign(redacciones.get(tabId), d)),
      addAttachment: anotar("compose.addAttachment", async (tabId, a) => ({ id: 1, name: a.name,
        bytes: Buffer.from(await a.file.arrayBuffer()).toString("hex") })),
      saveMessage: anotar("compose.saveMessage", () => (m.sinGuardar ? { mode: "draft", messages: [] }
        : { mode: "draft", messages: [cabeceraApi(77, { subject: "Re: x" })] })),
      onAfterSave: evento(),
    },
    tabs: {
      get: anotar("tabs.get", id => ({ id, windowId: id + 1000 })),
      query: anotar("tabs.query", () => [...redacciones.keys()].map(id => ({ id, windowId: id + 1000 }))),
    },
    windows: { remove: anotar("windows.remove", () => undefined) },
    messageDisplay: { open: anotar("messageDisplay.open", () => ({ id: 8 })) },
    addressBooks: {
      list: anotar("addressBooks.list", () => [{ id: "ab1", name: "Personal" }]),
      contacts: { query: anotar("addressBooks.contacts.query", () => [{ parentId: "ab1", vCard: "BEGIN:VCARD" }]) },
    },
  };
  return m;
}

function cargar(messenger, conModule) {
  const ctx = { messenger, File, Blob, btoa, atob, console, setTimeout: () => 0 };
  if (conModule) {
    ctx.module = { exports: {} };
  }
  vm.createContext(ctx);
  vm.runInContext(FUENTE_ORDENES, ctx, { filename: "ordenes.js" });
  vm.runInContext(FUENTE_FONDO, ctx, { filename: "fondo.js" });
  return ctx;
}

// Lo que sale del contexto de vm tiene otros prototipos: se compara por su forma en JSON.
const plano = x => (x === undefined ? null : JSON.parse(JSON.stringify(x)));
const igual = (a, b, mensaje) => assert.deepEqual(plano(a), plano(b), mensaje);
const nombres = (m, prefijo) => m.llamadas.filter(([n]) => n.startsWith(prefijo)).map(([n, a]) => [n, a]);
const pruebas = [];
const prueba = (nombre, f) => pruebas.push([nombre, f]);

// --- órdenes -------------------------------------------------------------------------------------------------
prueba("ping y cuentas", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  igual((await o.ping()).cliente, "161.0");
  const c = await o.cuentas();
  assert.equal(c.predeterminada, "account1");
  igual(c.cuentas[0].identidades[0], { id: "id1", email: "persona@ejemplo.test", nombre: "Persona Prueba",
    cuenta: "account1", firma: "<b>P</b>", firma_texto: false, html: true });
  assert.equal(c.cuentas[0].raiz, "account1://");
});

prueba("carpetas: el árbol aplanado, con conteo solo si se pide", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const sin = await o.carpetas({ cuenta: "account1" });
  igual(sin.map(f => [f.nombre, f.nivel, f.padre]), [["Root", 0, null],
    ["Bandeja de entrada", 1, "account1://"], ["Sub", 2, "account1://Inbox"], ["Papelera", 1, "account1://"]]);
  assert.equal(nombres(m, "folders.getFolderInfo").length, 0);
  const con = await o.carpetas({ cuenta: "account1", conteo: true });
  assert.equal(con[1].total, "account1://Inbox".length);
  igual(con[3].especial, ["trash"]);
  await assert.rejects(o.carpetas({ cuenta: "nadie" }), /no existe la cuenta/);
});

prueba("listar: ordena la API, corta en n y cierra la lista", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const r = await o.listar({ carpeta: "account1://Inbox", n: 3 });
  igual(r.map(x => x.id), [5, 4, 3]);
  igual(nombres(m, "messages.list")[0][1], ["account1://Inbox", { sortType: "date", sortOrder: "descending" }]);
  assert.equal(nombres(m, "messages.abortList").length, 1);
  assert.equal(r[0].fecha, "2026-11-25T13:00:00.000Z");
  assert.equal(r[0].message_id, "m5@ejemplo.test");
  assert.equal(r[0].carpeta.especial[0], "inbox");
  const nl = await o.listar({ carpeta: "account1://Inbox", n: 10, noLeidos: true });
  igual(nl.map(x => x.id), [5, 3, 1]);
  assert.equal(nombres(m, "messages.query")[0][1][0].read, false);
});

prueba("consultar: filtro de autor, tope y truncado", async () => {
  const m = crearMessenger();
  m.mensajes.get(2).author = "Bruno Ensayo <bruno@ejemplo.test>";
  const o = cargar(m, true).crearOrdenes(m);
  const r = await o.consultar({ consulta: { folderId: "account1://Inbox" }, autorContiene: "BRUNO" });
  igual(r.mensajes.map(x => x.id), [2]);
  assert.equal(r.truncado, false);
  assert.equal(nombres(m, "messages.query")[0][1][0].messagesPerPage, 500);
  const t = await o.consultar({ consulta: { folderId: "account1://Inbox" }, tope: 3 });
  assert.equal(t.mensajes.length, 3);
  assert.equal(t.truncado, true);
});

prueba("detalles_lista y mensaje entero: adjuntos y el asunto con su «Re: »", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  igual(await o.detalles_lista({ ids: [1, 3, 4] }), {
    1: { adjuntos: 1, asunto: "Re: Asunto 1" }, 3: { adjuntos: 1, asunto: null }, 4: { adjuntos: null,
      asunto: "Re: Asunto 4" } });
  assert.equal((await o.mensaje({ id: 1 })).asunto, "Asunto 1");
  assert.equal((await o.mensaje({ id: 1, entero: true })).asunto, "Re: Asunto 1");
  assert.equal((await o.mensaje({ id: 3, entero: true })).asunto, "Asunto 3");
});

prueba("leer: texto, html, cabeceras del hilo y adjuntos", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const r = await o.leer({ id: 1 });
  assert.equal(r.texto, "texto plano");
  assert.equal(r.message_id, "<m1@ejemplo.test>");
  assert.equal(r.en_respuesta_a, "<m0@ejemplo.test>");
  assert.equal(r.cabecera.asunto, "Re: Asunto 1");
  igual(r.adjuntos[0], { nombre: "a.pdf", parte: "1.2", tipo: "application/pdf", tamano: 3,
    disposicion: "attachment", cid: "" });
  assert.equal((await o.leer({ id: 2 })).texto, "solo html");
});

prueba("crudo y adjunto en base64", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const crudo = Buffer.from((await o.crudo({ id: 1 })).b64, "base64");
  igual([...crudo.slice(-9)], [0xff, 0, ..."binario"].map(x => (typeof x === "string" ? x.charCodeAt(0) : x)));
  igual(nombres(m, "messages.getRaw")[0][1][1], { data_format: "BinaryString" });
  const a = await o.adjunto({ id: 1, parte: "1.2" });
  igual([...Buffer.from(a.b64, "base64")], [0, 1, 254, 255]);
});

prueba("cambios: actualizar, mover con el id nuevo, importar y crear carpeta", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  assert.equal((await o.actualizar_mensaje({ id: 1, cambios: { read: true } })).leido, true);
  const r = await o.mover({ ids: [2], carpeta: "account1://Trash" });
  igual(r, [{ origen: 2, nuevo: 100 }]);
  igual(nombres(m, "messages.move")[0][1], [[2], "account1://Trash"]);
  const h = await o.importar({ carpeta: "account1://Drafts", b64: Buffer.from("Subject: ñ").toString("base64"),
    propiedades: { read: true } });
  assert.equal(h.asunto, Buffer.from("Subject: ñ").toString("latin1"));
  const [archivo, carpeta, props] = nombres(m, "messages.import")[0][1];
  assert.equal(archivo.type, "message/rfc822");
  igual([carpeta, props], ["account1://Drafts", { read: true }]);
  assert.equal((await o.crear_carpeta({ padre: "account1://", nombre: "Obras" })).nombre, "Obras");
  // `importar` crea las carpetas con su nombre exacto: con barra y con porcentaje también (el esquema pide texto).
  assert.equal((await o.crear_carpeta({ padre: "account1://", nombre: "Ofertas/2026 100%" })).nombre, "Ofertas/2026 100%");
  igual(nombres(m, "folders.create").map(c => c[1][1]), ["Obras", "Ofertas/2026 100%"]);
});

prueba("redactar: cada tipo abre la redacción que corresponde", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const n = await o.redactar({ tipo: "nuevo", detalles: { to: ["b@ejemplo.test"], subject: "Hola" } });
  igual(nombres(m, "compose.beginNew")[0][1], [null, { to: ["b@ejemplo.test"], subject: "Hola" }]);
  assert.equal(n.detalles.body, "<html><body>FIRMA</body></html>");
  await o.redactar({ tipo: "responder", id: 1 });
  await o.redactar({ tipo: "responder_todos", id: 1 });
  const r = await o.redactar({ tipo: "reenviar", id: 1, detalles: { to: ["c@ejemplo.test"] } });
  igual(nombres(m, "compose.beginReply").map(x => x[1].slice(0, 2)), [[1, "replyToSender"], [1, "replyToAll"]]);
  igual(nombres(m, "compose.beginForward")[0][1], [1, "forwardInline", { to: ["c@ejemplo.test"] }]);
  igual(r.detalles.to, []);
  assert.equal(r.detalles.type, "forward");
  await assert.rejects(o.redactar({ tipo: "enviar", id: 1 }), /desconocido/);
});

prueba("redactar: Reply-To y las cabeceras del hilo del mensaje relacionado", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const n = await o.redactar({ tipo: "nuevo" });
  igual(n.detalles.replyTo, []);
  assert.equal(n.detalles.relatedHeaders, null, "un mail nuevo no tiene mensaje relacionado");
  assert.equal(nombres(m, "messages.getHeaders").length, 0);
  const r = await o.redactar({ tipo: "responder", id: 1 });
  igual(r.detalles.relatedHeaders, { messageId: "<m1@ejemplo.test>", inReplyTo: "<m0@ejemplo.test>",
    references: "" });
  igual(nombres(m, "messages.getHeaders").map(x => x[1]), [[1]]);
  const f = await o.redactar({ tipo: "reenviar", id: 2 });
  assert.equal(f.detalles.relatedHeaders.messageId, "<m2@ejemplo.test>");
  // Sin las cabeceras del respondido no se sabe el hilo que Thunderbird puso: la redacción se cierra y la orden falla.
  const cerradas = nombres(m, "windows.remove").length;
  await assert.rejects(o.redactar({ tipo: "responder", id: 3 }), /no se pudieron leer las cabeceras del mensaje respondido/);
  assert.equal(nombres(m, "windows.remove").length, cerradas + 1);
  m.compose.getComposeDetails = async () => ({ type: "reply", relatedMessageId: 1,
    replyTo: ["Persona <persona@ejemplo.test>"] });
  igual((await o.redactar({ tipo: "responder", id: 1 })).detalles.replyTo, ["Persona <persona@ejemplo.test>"]);
});

prueba("guardar_redaccion: Reply-To va en los cambios de la redacción", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const t = await o.redactar({ tipo: "responder", id: 1 });
  await o.guardar_redaccion({ pestana: t.pestana, detalles: { to: ["Ana <ana@ejemplo.test>"],
    cc: ["catchall@ejemplo.test"], bcc: [], replyTo: ["persona@ejemplo.test"], subject: "Re: x", body: "<p>y</p>" } });
  igual(nombres(m, "compose.setComposeDetails")[0][1][1].replyTo, ["persona@ejemplo.test"]);
});

prueba("guardar_redaccion: cambios, adjuntos, guardado como borrador y cierre", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const t = await o.redactar({ tipo: "responder", id: 1 });
  const g = await o.guardar_redaccion({ pestana: t.pestana, detalles: { body: "<p>nuevo</p>" },
    adjuntos: [{ nombre: "x.bin", b64: Buffer.from([7, 8]).toString("base64") }], cerrar: true });
  assert.equal(g.borrador.id, 77);
  const pasos = m.llamadas.map(([n]) => n).filter(n => /compose\.(set|add|save)|windows/.test(n));
  igual(pasos, ["compose.setComposeDetails", "compose.addAttachment", "compose.saveMessage",
    "compose.setComposeDetails", "windows.remove"]);
  igual(nombres(m, "compose.saveMessage")[0][1], [60, { mode: "draft" }]);
  igual(nombres(m, "compose.setComposeDetails")[1][1], [60, { isModified: false }]);
  igual(nombres(m, "windows.remove")[0][1], [1060]);
  const adj = await nombres(m, "compose.addAttachment")[0][1][1].file.arrayBuffer();
  igual([...new Uint8Array(adj)], [7, 8]);
  const t2 = await o.redactar({ tipo: "nuevo" });
  await o.guardar_redaccion({ pestana: t2.pestana, detalles: {} });
  assert.equal(nombres(m, "windows.remove").length, 1, "sin cerrar, la ventana queda");
});

prueba("redacciones, abrir y libretas", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  await o.redactar({ tipo: "responder", id: 2 });
  igual(await o.redacciones(), [{ pestana: 60, ventana: 1060, asunto: "Re: x", tipo: "reply",
    relacionado: 2, borrador: null }]);
  igual(nombres(m, "tabs.query")[0][1], [{ type: "messageCompose" }]);
  await o.abrir({ id: 1 });
  igual(nombres(m, "messageDisplay.open")[0][1], [{ messageId: 1, location: "window" }]);
  igual(await o.libretas({ buscar: "ana" }), [{ libreta: "Personal", vcard: "BEGIN:VCARD" }]);
});

prueba("ninguna orden envía ni borra para siempre", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  igual(Object.keys(o).filter(k => /envi|send|borr|delete/i.test(k)), []);
  assert.doesNotMatch(FUENTE_ORDENES + FUENTE_FONDO, /messenger\.[A-Za-z.]*\.(sendMessage|delete|deleteAttachments)\(/);
});

// --- fondo ---------------------------------------------------------------------------------------------------
function puerto() {
  const p = { enviados: [], onMessage: evento(), onDisconnect: evento() };
  p.postMessage = x => p.enviados.push(x);
  return p;
}

prueba("fondo: junta los trozos, atiende y contesta por el puerto", async () => {
  const m = crearMessenger();
  const p = puerto();
  m.runtime.connectNative = nombre => {
    assert.equal(nombre, "mail.thunderbird.puente");
    return p;
  };
  const ctx = cargar(m, true);
  const pu = ctx.module.exports.crearPuente(m, ctx.crearOrdenes(m), { setTimeout: () => 0 });
  pu.conectar();
  assert.equal(p.enviados[0].tipo, "hola");
  const pedido = JSON.stringify({ orden: "mensaje", args: { id: 1 } });
  assert.equal(await pu.recibir({ id: 9, trozo: pedido.slice(0, 10), fin: false }), null);
  const r = await pu.recibir({ id: 9, trozo: pedido.slice(10), fin: true });
  assert.equal(r.ok, true);
  assert.equal(r.resultado.asunto, "Asunto 1");
  igual(p.enviados[1], r);
  assert.equal(pu.estado().trozos, 0);
  const d = await pu.recibir({ id: 10, orden: "toString", args: {} });
  igual([d.ok, d.tipo], [false, "OrdenDesconocida"]);
  const e = await pu.recibir({ id: 11, orden: "mensaje", args: { id: 999 } });
  igual([e.ok, e.error], [false, "Message not found: 999."]);
});

prueba("fondo: reintenta a 1, 5 y 15 s y vuelve a empezar cuando el host contesta", async () => {
  const m = crearMessenger();
  const esperas = [];
  let p = puerto();
  m.runtime.connectNative = () => p;
  const ctx = cargar(m, true);
  const pu = ctx.module.exports.crearPuente(m, ctx.crearOrdenes(m), { setTimeout: (f, ms) => esperas.push(ms) });
  pu.conectar();
  for (let i = 0; i < 4; i++) {
    const viejo = p;
    p = puerto();
    viejo.onDisconnect.disparar();
    pu.conectar();
  }
  igual(esperas, [1000, 5000, 15000], "después queda la alarma de cada minuto");
  await pu.recibir({ tipo: "hola", host: 1 });
  const viejo = p;
  viejo.onDisconnect.disparar();
  igual(esperas, [1000, 5000, 15000, 1000]);
  m.runtime.connectNative = () => {
    throw new Error("sin host");
  };
  pu.conectar();
  assert.equal(pu.estado().conectado, false);
});

prueba("fondo: la respuesta va por el puerto que trajo el pedido; si se cayó, se descarta", async () => {
  const m = crearMessenger();
  let a = puerto();
  const b = puerto();
  m.runtime.connectNative = () => a;
  let soltar;
  const ordenes = {
    lento: () => new Promise(r => {
      soltar = r;
    }),
    rapido: async () => "listo",
  };
  const ctx = cargar(m, true);
  const pu = ctx.module.exports.crearPuente(m, ordenes, { setTimeout: () => 0 });
  pu.conectar();
  a.onMessage.disparar({ id: 1, orden: "lento", args: {} });
  a.onDisconnect.disparar();
  m.runtime.connectNative = () => b;
  pu.conectar();
  soltar("tarde");
  await new Promise(r => setImmediate(r));
  igual(a.enviados.map(x => x.tipo || x.id), ["hola"], "el puerto caído no recibe nada");
  igual(b.enviados.map(x => x.tipo || x.id), ["hola"], "la respuesta vieja no entra en la conexión nueva");
  b.onMessage.disparar({ id: 1, orden: "rapido", args: {} });
  await new Promise(r => setImmediate(r));
  igual(b.enviados[1], { id: 1, ok: true, resultado: "listo" });
  const trozo = JSON.stringify({ orden: "rapido", args: {} });
  a = puerto();
  b.onMessage.disparar({ id: 2, trozo: trozo.slice(0, 5), fin: false });
  b.onDisconnect.disparar();
  m.runtime.connectNative = () => a;
  pu.conectar();
  a.onMessage.disparar({ id: 2, trozo: trozo.slice(5), fin: true });
  await new Promise(r => setImmediate(r));
  igual(a.enviados.slice(1), [{ id: 2, ok: false, tipo: "Protocolo", error: "pedido partido incompleto o ilegible" }],
    "un trozo de otra conexión no se junta con los de esta");
});

prueba("redacción: la ventana queda atada al borrador que guardó, y sin mensaje guardado no se cierra", async () => {
  const m = crearMessenger();
  const o = cargar(m, true).crearOrdenes(m);
  const t = await o.redactar({ tipo: "nuevo" });
  await o.guardar_redaccion({ pestana: t.pestana, detalles: {} });
  igual((await o.redacciones()).map(r => r.borrador), [77]);
  m.compose.onAfterSave.disparar({ id: t.pestana }, { mode: "draft", messages: [cabeceraApi(78)] });
  igual((await o.redacciones()).map(r => r.borrador), [78], "un guardado desde la ventana la vuelve a atar");
  m.compose.onAfterSave.disparar({ id: t.pestana }, { mode: "draft", error: "falló", messages: [] });
  igual((await o.redacciones()).map(r => r.borrador), [78]);
  const d = await o.redactar({ tipo: "responder", id: 1 });
  m.compose.getComposeDetails = async () => ({ type: "draft", relatedMessageId: 5, subject: "x" });
  igual((await o.redacciones()).find(r => r.pestana === d.pestana).borrador, 5, "un borrador abierto desde Borradores");
  m.sinGuardar = true;
  const g = await o.guardar_redaccion({ pestana: d.pestana, detalles: {}, cerrar: true });
  igual(g, { borrador: null });
  igual(nombres(m, "windows.remove"), [], "sin mensaje guardado la ventana no se cierra");
});

prueba("fondo como script de Thunderbird: oyentes, alarma y conexión al cargar", async () => {
  const m = crearMessenger();
  const p = puerto();
  let conexiones = 0;
  m.runtime.connectNative = () => {
    conexiones++;
    return p;
  };
  cargar(m, false);
  assert.equal(conexiones, 1);
  igual(nombres(m, "alarms.create")[0][1], ["puente-mail", { periodInMinutes: 1 }]);
  for (const ev of [m.runtime.onStartup, m.runtime.onInstalled, m.alarms.onAlarm]) {
    assert.equal(ev.oyentes.length, 1);
    igual(ev.disparar(), [undefined], "un oyente que devuelve el puerto rompe el clonado");
  }
});

(async () => {
  let fallas = 0;
  for (const [nombre, f] of pruebas) {
    try {
      await f();
      console.log(`ok     ${nombre}`);
    } catch (e) {
      fallas++;
      console.log(`FALLA  ${nombre}\n${e && e.stack}`);
    }
  }
  console.log(`${pruebas.length - fallas} de ${pruebas.length} bien`);
  if (process.env.MAIL_TB_LLAMADAS) {
    const aPlano = v => (v instanceof File ? { __instancia__: "File" } : v);
    fs.writeFileSync(process.env.MAIL_TB_LLAMADAS, JSON.stringify(TODAS.map(([n, args]) =>
      [n, args.map(aPlano)]), (k, v) => (v instanceof File ? { __instancia__: "File" } : v)));
  }
  process.exit(fallas ? 1 : 0);
})();
