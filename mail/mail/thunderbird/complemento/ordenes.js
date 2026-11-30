"use strict";
/*
 * Las órdenes que el puente le pide al complemento (CONTRATO §7.2).
 *
 * Cada orden es una traducción corta a la API de extensiones de Thunderbird (`messenger.*`), comprobada contra los
 * esquemas que trae Thunderbird 161 (omni.ja, chrome/messenger/content/messenger/schemas). La lógica del correo
 * (carpetas por alias, ids, políticas, borradores) vive en Python: acá solo se llama a la API y se devuelve lo que
 * dice, en objetos planos que viajan por JSON.
 *
 * Lo que este archivo no hace, a propósito: enviar (`compose.send`, `messages.send`) y borrar para siempre
 * (`messagesDelete`). El manifiesto no pide esos permisos: aunque un pedido lo intentara, la API lo rechaza.
 *
 * Se carga como script clásico en el fondo del complemento y también en Node para las pruebas
 * (`crearOrdenes(messengerSimulado)`).
 */

function aBase64(bytes) {
  let s = "";
  const paso = 0x8000;
  for (let i = 0; i < bytes.length; i += paso) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + paso));
  }
  return btoa(s);
}

function deBase64(b64) {
  const s = atob(b64 || "");
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) {
    out[i] = s.charCodeAt(i);
  }
  return out;
}

function crearOrdenes(messenger) {
  // La sesión de este complemento: cambia cuando Thunderbird se reinicia (y con él los ids de la API). Va en cada
  // cabecera para que el id de la CLI no sirva en otra sesión.
  const SESION = Math.random().toString(36).slice(2, 10);

  // La ventana de redacción y el borrador que guardó: `compose.saveMessage` y cada guardado desde la ventana
  // (`compose.onAfterSave`) la atan a su mensaje en Borradores, por id. Así un borrador abierto se reconoce por lo que
  // es, no por su asunto.
  const borradorDe = new Map();
  if (messenger.compose && messenger.compose.onAfterSave) {
    messenger.compose.onAfterSave.addListener((tab, info) => {
      const m = info && !info.error && info.messages && info.messages[0];
      if (tab && m) {
        borradorDe.set(tab.id, m.id);
      }
    });
  }

  // Por forma y no con `instanceof Date`: la fecha puede venir de otro compartimento (otro `Date`).
  const fecha = d => (d && typeof d.toISOString === "function" ? d.toISOString() : d == null ? null : String(d));

  function carpeta(f) {
    if (!f) {
      return null;
    }
    return {
      id: f.id,
      cuenta: f.accountId,
      nombre: f.name,
      ruta: f.path,
      especial: f.specialUse || [],
      raiz: !!f.isRoot,
    };
  }

  function cabecera(m) {
    if (!m) {
      return null;
    }
    return {
      id: m.id,
      fecha: fecha(m.date),
      autor: m.author || "",
      asunto: m.subject || "",
      para: m.recipients || [],
      cc: m.ccList || [],
      cco: m.bccList || [],
      leido: !!m.read,
      bandera: !!m.flagged,
      message_id: m.headerMessageId || "",
      carpeta: carpeta(m.folder),
      tamano: m.size || 0,
      externo: !!m.external,
      sesion: SESION,
    };
  }

  function identidad(i) {
    return {
      id: i.id,
      email: i.email || "",
      nombre: i.name || "",
      cuenta: i.accountId || null,
      firma: i.signature || "",
      firma_texto: !!i.signatureIsPlainText,
      html: i.composeHtml !== false,
    };
  }

  // Recorre una MessageList entera (messages.list / messages.query) y corta en `tope`.
  async function recorrer(primera, tope, filtro) {
    const out = [];
    let lista = await primera;
    let truncado = false;
    for (;;) {
      for (const m of lista.messages || []) {
        if (filtro && !filtro(m)) {
          continue;
        }
        out.push(m);
        if (out.length >= tope) {
          truncado = true;
          break;
        }
      }
      if (truncado || !lista.id) {
        if (lista.id) {
          await messenger.messages.abortList(lista.id);
        }
        break;
      }
      lista = await messenger.messages.continueList(lista.id);
    }
    return { mensajes: out, truncado };
  }

  function porFecha(a, b) {
    return String(b.fecha || "").localeCompare(String(a.fecha || ""));
  }

  async function cabeceras(id) {
    let crudas = {};
    try {
      crudas = await messenger.messages.getHeaders(id);
    } catch (e) {
      crudas = {};
    }
    const cab = {};
    for (const [k, v] of Object.entries(crudas || {})) {
      cab[k.toLowerCase()] = Array.isArray(v) ? v : [v];
    }
    return cab;
  }

  async function asuntoEntero(id) {
    const cab = await cabeceras(id);
    return cab.subject && cab.subject.length ? cab.subject[0] : null;
  }

  async function idsEn(folderId, headerMessageId) {
    const r = await recorrer(messenger.messages.query({ folderId, headerMessageId }), 1000);
    return r.mensajes.map(m => m.id);
  }

  async function cerrarRedaccion(pestana) {
    const tab = await messenger.tabs.get(pestana);
    try {
      await messenger.compose.setComposeDetails(pestana, { isModified: false });
    } catch (e) {
      // una redacción a medio cargar no acepta cambios: se cierra igual
    }
    await messenger.windows.remove(tab.windowId);
  }

  function detallesPlanos(d) {
    const lista = v => (Array.isArray(v) ? v : v == null || v === "" ? [] : [v]);
    return {
      identityId: d.identityId || null,
      from: d.from || null,
      to: lista(d.to),
      cc: lista(d.cc),
      bcc: lista(d.bcc),
      subject: d.subject || "",
      body: d.body == null ? null : d.body,
      plainTextBody: d.plainTextBody == null ? null : d.plainTextBody,
      isPlainText: !!d.isPlainText,
      replyTo: lista(d.replyTo),
      type: d.type || null,
      relatedMessageId: d.relatedMessageId || null,
    };
  }

  // Las cabeceras del hilo del mensaje respondido o reenviado: con ellas Python arma In-Reply-To y References del
  // borrador (la API de redacción no las devuelve ni deja escribirlas). Si no se pueden leer, levanta: unas cabeceras
  // vacías dirían «sin hilo» cuando Thunderbird sí lo puso en el borrador.
  async function cabecerasDelRelacionado(d) {
    if (!d.relatedMessageId || (d.type !== "reply" && d.type !== "forward")) {
      return null;
    }
    const cab = {};
    for (const [k, v] of Object.entries((await messenger.messages.getHeaders(d.relatedMessageId)) || {})) {
      cab[k.toLowerCase()] = Array.isArray(v) ? v : [v];
    }
    const primero = k => (cab[k] && cab[k].length ? cab[k][0] : "");
    return { messageId: primero("message-id"), inReplyTo: primero("in-reply-to"), references: primero("references") };
  }

  return {
    async ping() {
      const info = await messenger.runtime.getBrowserInfo();
      return { complemento: messenger.runtime.getManifest().version, cliente: info.version, sesion: SESION };
    },

    // --- casillas y carpetas -----------------------------------------------------------------------------
    async cuentas() {
      const cuentas = await messenger.accounts.list(false);
      const pred = await messenger.accounts.getDefault(false);
      return {
        predeterminada: pred ? pred.id : null,
        cuentas: cuentas.map(a => ({
          id: a.id,
          nombre: a.name,
          tipo: a.type,
          raiz: a.rootFolder ? a.rootFolder.id : null,
          identidades: (a.identities || []).map(identidad),   // la predeterminada va primero
        })),
      };
    },

    async carpetas({ cuenta, conteo = false }) {
      const a = await messenger.accounts.get(cuenta, false);
      if (!a) {
        throw new Error(`no existe la cuenta ${cuenta}`);
      }
      const raiz = a.rootFolder;
      const out = [Object.assign(carpeta(raiz), { padre: null, nivel: 0, total: null, no_leidos: null })];
      const subs = await messenger.folders.getSubFolders(raiz.id, true);
      async function bajar(f, padre, nivel) {
        let info = {};
        if (conteo) {
          try {
            info = await messenger.folders.getFolderInfo(f.id);
          } catch (e) {
            info = {};
          }
        }
        out.push(Object.assign(carpeta(f), {
          padre,
          nivel,
          total: info.totalMessageCount == null ? null : info.totalMessageCount,
          no_leidos: info.unreadMessageCount == null ? null : info.unreadMessageCount,
        }));
        for (const s of f.subFolders || []) {
          await bajar(s, f.id, nivel + 1);
        }
      }
      for (const s of subs) {
        await bajar(s, raiz.id, 1);
      }
      return out;
    },

    async crear_carpeta({ padre, nombre }) {
      return carpeta(await messenger.folders.create(padre, nombre));
    },

    // --- lectura -----------------------------------------------------------------------------------------
    async listar({ carpeta: folderId, n = 20, noLeidos = false }) {
      if (noLeidos) {
        // El filtro va a la base de la carpeta; el orden, acá: query no ordena.
        const r = await recorrer(messenger.messages.query({ folderId, read: false }), 100000);
        return r.mensajes.map(cabecera).sort(porFecha).slice(0, n);
      }
      const r = await recorrer(messenger.messages.list(folderId, { sortType: "date", sortOrder: "descending" }), n);
      return r.mensajes.map(cabecera);
    },

    async consultar({ consulta, tope = 10000, autorContiene = null }) {
      const filtro = autorContiene
        ? m => (m.author || "").toLowerCase().includes(String(autorContiene).toLowerCase())
        : null;
      const info = Object.assign({ messagesPerPage: 500 }, consulta || {});
      const r = await recorrer(messenger.messages.query(info), tope, filtro);
      return { mensajes: r.mensajes.map(cabecera), truncado: r.truncado };
    },

    // Lo que la cabecera de la API no trae y una fila de `listar` sí: la cantidad de adjuntos y el asunto entero.
    // `MessageHeader.subject` es el asunto de la base de Thunderbird, que guarda las respuestas sin el «Re: ».
    async detalles_lista({ ids }) {
      const out = {};
      for (const id of ids || []) {
        const d = { adjuntos: null, asunto: null };
        try {
          d.adjuntos = (await messenger.messages.listAttachments(id)).length;
        } catch (e) {
          d.adjuntos = null;
        }
        d.asunto = await asuntoEntero(id);
        out[id] = d;
      }
      return out;
    },

    async mensaje({ id, entero = false }) {
      const c = cabecera(await messenger.messages.get(id));
      if (entero && c) {
        c.asunto = (await asuntoEntero(id)) || c.asunto;
      }
      return c;
    },

    async leer({ id }) {
      const m = await messenger.messages.get(id);
      const cab = await cabeceras(id);
      const primero = k => (cab[k] && cab[k].length ? cab[k][0] : "");
      const partes = await messenger.messages.listInlineTextParts(id);
      const adjuntos = await messenger.messages.listAttachments(id);
      let texto = partes.filter(p => p.contentType === "text/plain").map(p => p.content).join("\n");
      const html = partes.filter(p => p.contentType === "text/html").map(p => p.content).join("\n");
      if (!texto && html) {
        texto = await messenger.messengerUtilities.convertToPlainText(html);
      }
      const c = cabecera(m);
      c.asunto = primero("subject") || c.asunto;
      return {
        cabecera: c,
        message_id: primero("message-id"),
        en_respuesta_a: primero("in-reply-to"),
        referencias: primero("references"),
        texto,
        html,
        adjuntos: adjuntos.map(a => ({
          nombre: a.name,
          parte: a.partName,
          tipo: a.contentType,
          tamano: a.size,
          disposicion: a.contentDisposition || "",
          cid: a.contentId || "",
        })),
      };
    },

    async crudo({ id }) {
      const s = await messenger.messages.getRaw(id, { data_format: "BinaryString" });
      return { b64: btoa(s) };
    },

    async adjunto({ id, parte }) {
      const f = await messenger.messages.getAttachmentFile(id, parte);
      return { nombre: f.name, b64: aBase64(new Uint8Array(await f.arrayBuffer())) };
    },

    async libretas({ buscar }) {
      const libros = await messenger.addressBooks.list(false);
      const nombres = {};
      for (const b of libros) {
        nombres[b.id] = b.name;
      }
      const contactos = await messenger.addressBooks.contacts.query({ searchString: buscar });
      return contactos.map(c => ({ libreta: nombres[c.parentId] || c.parentId || "", vcard: c.vCard || "" }));
    },

    // --- cambios -----------------------------------------------------------------------------------------
    async actualizar_mensaje({ id, cambios }) {
      await messenger.messages.update(id, cambios);
      return cabecera(await messenger.messages.get(id));
    },

    // `messages.move` no devuelve los ids nuevos: se buscan en el destino por Message-ID, descontando los que ya
    // estaban (un mismo Message-ID puede repetirse en una carpeta).
    async mover({ ids, carpeta: folderId }) {
      const antes = [];
      for (const id of ids) {
        const m = await messenger.messages.get(id);
        antes.push({ id, hmid: m.headerMessageId, previos: new Set(await idsEn(folderId, m.headerMessageId)) });
      }
      await messenger.messages.move(ids, folderId);
      const out = [];
      for (const a of antes) {
        let nuevo = null;
        for (let i = 0; i < 20 && nuevo == null; i++) {
          const ahora = (await idsEn(folderId, a.hmid)).filter(x => !a.previos.has(x));
          if (ahora.length) {
            nuevo = Math.max(...ahora);
          } else {
            await new Promise(r => setTimeout(r, 250));
          }
        }
        out.push({ origen: a.id, nuevo });
      }
      return out;
    },

    async importar({ carpeta: folderId, b64, propiedades }) {
      const archivo = new File([deBase64(b64)], "mensaje.eml", { type: "message/rfc822" });
      return cabecera(await messenger.messages.import(archivo, folderId, propiedades || {}));
    },

    // --- redacción (borradores) --------------------------------------------------------------------------
    // Abre la ventana de redacción del tipo pedido y devuelve lo que Thunderbird armó: cuerpo con firma y cita,
    // destinatarios del hilo, identidad. Python decide los cambios y los aplica con `guardar_redaccion`.
    async redactar({ tipo, id, detalles }) {
      let tab;
      if (tipo === "nuevo") {
        tab = await messenger.compose.beginNew(null, detalles || {});
      } else if (tipo === "responder" || tipo === "responder_todos") {
        tab = await messenger.compose.beginReply(id, tipo === "responder" ? "replyToSender" : "replyToAll",
          detalles || {});
      } else if (tipo === "reenviar") {
        tab = await messenger.compose.beginForward(id, "forwardInline", detalles || {});
      } else {
        throw new Error(`tipo de redacción desconocido: ${tipo}`);
      }
      const d = await messenger.compose.getComposeDetails(tab.id);
      const planos = detallesPlanos(d);
      try {
        planos.relatedHeaders = await cabecerasDelRelacionado(d);
      } catch (e) {
        await cerrarRedaccion(tab.id);
        throw new Error(`no se pudieron leer las cabeceras del mensaje ${d.type === "forward" ? "reenviado" : "respondido"}: ${e.message || e}`);
      }
      return { pestana: tab.id, ventana: tab.windowId, detalles: planos };
    },

    async guardar_redaccion({ pestana, detalles, adjuntos, cerrar = false }) {
      if (detalles && Object.keys(detalles).length) {
        await messenger.compose.setComposeDetails(pestana, detalles);
      }
      for (const a of adjuntos || []) {
        const archivo = new File([deBase64(a.b64)], a.nombre);
        await messenger.compose.addAttachment(pestana, { file: archivo, name: a.nombre });
      }
      const r = await messenger.compose.saveMessage(pestana, { mode: "draft" });
      const guardado = r && r.messages && r.messages.length ? r.messages[0] : null;
      if (!guardado) {
        // Sin el mensaje guardado no hay borrador que dar por bueno: la ventana queda abierta, con lo escrito.
        return { borrador: null };
      }
      if (cerrar) {
        await cerrarRedaccion(pestana);
        borradorDe.delete(pestana);
      } else {
        borradorDe.set(pestana, guardado.id);
      }
      return { borrador: cabecera(guardado) };
    },

    async descartar_redaccion({ pestana }) {
      await cerrarRedaccion(pestana);
      borradorDe.delete(pestana);
      return true;
    },

    async redacciones() {
      const tabs = await messenger.tabs.query({ type: "messageCompose" });
      const out = [];
      for (const t of tabs) {
        const d = await messenger.compose.getComposeDetails(t.id);
        // El borrador de la ventana: el que guardó (si la abrió este complemento o se guardó desde ella), o el que
        // la persona abrió desde Borradores (una redacción de tipo «draft» es sobre ese mensaje).
        const borrador = borradorDe.has(t.id) ? borradorDe.get(t.id)
          : d.type === "draft" ? d.relatedMessageId || null : null;
        out.push({ pestana: t.id, ventana: t.windowId, asunto: d.subject || "", tipo: d.type || null,
          relacionado: d.relatedMessageId || null, borrador });
      }
      return out;
    },

    async abrir({ id }) {
      const tab = await messenger.messageDisplay.open({ messageId: id, location: "window" });
      return { pestana: tab ? tab.id : null };
    },
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { crearOrdenes, aBase64, deBase64 };
}
