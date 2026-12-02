// ==========================================
// 1. CONFIGURACIÓN Y ESTADO GLOBAL
// ==========================================
const API_URL = 'http://localhost:8000/api';
let presupuestoTotal = 0;
let historialCompleto = [];
let movimientosCompletos = [];
let totalSuscripciones = 0;
let listaSuscripciones = [];
let limiteActual = 7;
let totalAhorradoMetas = 0;
let listaMetas = [];

// Historial conversacional de la sesión (últimos 10 mensajes con formato { role, content })
let historialChat = [];
const MAX_HISTORIAL_CHAT = 10;
let enviandoMensaje = false;

// Fecha filtrada activa en horario local (Por defecto inicia en HOY: "YYYY-MM-DD")
function obtenerFechaLocalHoy() {
    const ahora = new Date();
    const anio = ahora.getFullYear();
    const mes = String(ahora.getMonth() + 1).padStart(2, '0');
    const dia = String(ahora.getDate()).padStart(2, '0');
    return `${anio}-${mes}-${dia}`;
}

let fechaFiltroActiva = obtenerFechaLocalHoy();

const configVisual = {
    'comida': { icono: '<i class="fa-solid fa-utensils"></i>', color: 'bg-orange-100 text-orange-500' },
    'transporte': { icono: '<i class="fa-solid fa-car"></i>', color: 'bg-blue-100 text-blue-500' },
    'entretenimiento': { icono: '<i class="fa-solid fa-gamepad"></i>', color: 'bg-purple-100 text-purple-500' },
    'otros': { icono: '<i class="fa-solid fa-box"></i>', color: 'bg-gray-100 text-gray-500' },
    'ingreso': { icono: '<i class="fa-solid fa-arrow-trend-up"></i>', color: 'bg-emerald-100 text-emerald-600' },
    'abono_meta': { icono: '<i class="fa-solid fa-piggy-bank"></i>', color: 'bg-blue-100 text-blue-600' }
};

// Referencias del DOM
const chatForm = document.getElementById('chat-form');
const chatInput = document.getElementById('chat-input');
const chatContainer = document.getElementById('chat-container');
const listaTransacciones = document.getElementById('lista-transacciones');
const ctx = document.getElementById('gastosChart').getContext('2d');
const btnVerMas = document.getElementById('btn-ver-mas');
const btnAgregarFondos = document.getElementById('btn-agregar-fondos');

// Referencias del Calendario Integrado
const inputCalendario = document.getElementById('input-calendario');
const textoFechaDisplay = document.getElementById('texto-fecha-display');

// ==========================================
// 2. INICIALIZACIÓN DE LA GRÁFICA (Chart.js)
// ==========================================
const chart = new Chart(ctx, {
    type: 'doughnut',
    data: {
        labels: ['Comida', 'Transporte', 'Entretenimiento', 'Otros', 'Disponible'],
        datasets: [{
            data: [0, 0, 0, 0, 100],
            backgroundColor: ['#f97316', '#3b82f6', '#a855f7', '#6b7280', '#22c55e'],
            borderWidth: 0,
            hoverOffset: 4
        }]
    },
    options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: 'right', labels: { usePointStyle: true, padding: 20 } } }
    }
});

// ==========================================
// 3. FUNCIONES DE CARGA Y ACTUALIZACIÓN
// ==========================================

async function cargarDatosIniciales() {
    try {
        // 1. Presupuesto Total
        const resPresupuesto = await fetch(`${API_URL}/presupuesto`);
        const dataPresupuesto = await resPresupuesto.json();
        presupuestoTotal = dataPresupuesto.presupuesto_total || 0;

        // 2. Suscripciones
        const resSuscripciones = await fetch(`${API_URL}/suscripciones`);
        const dataSuscripciones = await resSuscripciones.json();
        totalSuscripciones = dataSuscripciones.total_comprometido || 0;
        listaSuscripciones = dataSuscripciones.lista || []; 

        // 3. Historial de Gastos (para gráfica y saldo disponible global)
        const resHistorial = await fetch(`${API_URL}/historial`);
        const historial = await resHistorial.json();
        historialCompleto = historial.slice().reverse(); 

        // 4. Movimientos Unificados (Gastos + Ingresos + Abonos a Metas)
        const resMovimientos = await fetch(`${API_URL}/movimientos`);
        movimientosCompletos = await resMovimientos.json();

        // 5. Obtener Metas de Ahorro
        const resMetas = await fetch(`${API_URL}/metas`);
        const dataMetas = await resMetas.json();
        totalAhorradoMetas = dataMetas.total_ahorrado || 0;
        listaMetas = dataMetas.lista || [];

        // 6. Actualizar interfaz una sola vez con todos los datos cargados
        actualizarDashboard();
    } catch (error) {
        console.error("Error al cargar datos:", error);
    }
}

function filtrarPorFecha(lista) {
    return lista.filter(item => {
        if (!item.fecha) return true;
        return item.fecha === fechaFiltroActiva;
    });
}

function actualizarTextoFechaDisplay(fechaStr) {
    if (!textoFechaDisplay) return;
    
    const hoy = obtenerFechaLocalHoy();
    if (fechaStr === hoy) {
        textoFechaDisplay.innerText = "Hoy";
    } else {
        const partes = fechaStr.split('-');
        textoFechaDisplay.innerText = `${partes[2]}/${partes[1]}/${partes[0]}`;
    }
}

function actualizarDashboard() {
    // 1. Filtrar gastos por fecha activa (para tarjeta Gastado y Gráfica)
    const gastosFiltrados = filtrarPorFecha(historialCompleto);
    const totalGastadoFiltrado = gastosFiltrados.reduce((acc, g) => acc + g.monto, 0);

    // 2. Disponible Global Real (Restando gastos globales + suscripciones + metas de ahorro)
    const totalGastadoHistorico = historialCompleto.reduce((acc, g) => acc + g.monto, 0);
    const restanteRealGlobal = presupuestoTotal - totalGastadoHistorico - totalSuscripciones - totalAhorradoMetas;

    // 3. Totales por categoría (Para la dona)
    const categorias = { comida: 0, transporte: 0, entretenimiento: 0, otros: 0 };
    gastosFiltrados.forEach(g => {
        const cat = g.categoria ? g.categoria.toLowerCase() : 'otros';
        if (categorias.hasOwnProperty(cat)) {
            categorias[cat] += g.monto;
        } else {
            categorias.otros += g.monto;
        }
    });

    // 4. Actualizar Gráfica
    const disponibleParaGrafica = restanteRealGlobal > 0 ? restanteRealGlobal : 0;
    chart.data.datasets[0].data = [
        categorias.comida,
        categorias.transporte,
        categorias.entretenimiento,
        categorias.otros,
        disponibleParaGrafica
    ];
    chart.update();

    // 5. Actualizar Textos y Tarjetas
    const textoGastado = document.getElementById('monto-gastado');
    const textoComprometido = document.getElementById('monto-comprometido');
    const textoDisponible = document.getElementById('monto-disponible');

    if (textoGastado) textoGastado.innerText = `$${totalGastadoFiltrado.toFixed(2)}`;
    if (textoComprometido) textoComprometido.innerText = `$${totalSuscripciones.toFixed(2)}`;
    
    if (textoDisponible) {
        if (restanteRealGlobal < 0) {
            textoDisponible.innerText = `-$${Math.abs(restanteRealGlobal).toFixed(2)}`;
            textoDisponible.classList.add('text-red-600');
        } else {
            textoDisponible.innerText = `$${restanteRealGlobal.toFixed(2)}`;
            textoDisponible.classList.remove('text-red-600');
        }
    }

    // 6. Renderizar Listas (Movimientos unificados filtrados por fecha + Metas)
    const movimientosFiltrados = filtrarPorFecha(movimientosCompletos);
    renderizarListaTransacciones(movimientosFiltrados);
    renderizarMetas();
}

function renderizarListaTransacciones(movimientosFiltrados) {
    listaTransacciones.innerHTML = '';
    const movimientosAMostrar = movimientosFiltrados.slice(0, limiteActual);

    if (movimientosAMostrar.length === 0) {
        listaTransacciones.innerHTML = '<p class="text-center text-gray-400 text-sm py-4">No hay movimientos registrados en esta fecha.</p>';
        if (btnVerMas) btnVerMas.classList.add('hidden');
        return;
    }

    movimientosAMostrar.forEach(mov => {
        const tipo = mov.tipo || 'gasto';
        const tituloOriginal = mov.titulo || 'Otros';
        const tituloLimpio = tituloOriginal.charAt(0).toUpperCase() + tituloOriginal.slice(1);
        const fechaVisual = mov.fecha ? mov.fecha : "Fecha desc.";

        let visual = configVisual['otros'];
        let montoHtml = `<span class="font-bold text-red-600 transition-all group-hover:mr-20">-$${mov.monto.toFixed(2)}</span>`;
        let accionesHtml = '';

        if (tipo === 'ingreso') {
            visual = configVisual['ingreso'];
            montoHtml = `<span class="font-bold text-emerald-600">+$${mov.monto.toFixed(2)}</span>`;
        } else if (tipo === 'abono_meta') {
            visual = configVisual['abono_meta'];
            montoHtml = `<span class="font-bold text-blue-600">$${mov.monto.toFixed(2)}</span>`;
        } else {
            const catClave = tituloOriginal.toLowerCase();
            visual = configVisual[catClave] || configVisual['otros'];
            accionesHtml = `
                <div class="absolute right-3 opacity-0 group-hover:opacity-100 transition-opacity flex gap-1">
                    <button onclick="editarGasto(${mov.id}, ${mov.monto})" class="text-blue-500 hover:text-white hover:bg-blue-500 bg-blue-50 w-8 h-8 rounded-full flex items-center justify-center transition-colors shadow-sm" title="Editar monto">
                        <i class="fa-solid fa-pen text-xs"></i>
                    </button>
                    <button onclick="borrarGasto(${mov.id})" class="text-red-500 hover:text-white hover:bg-red-500 bg-red-50 w-8 h-8 rounded-full flex items-center justify-center transition-colors shadow-sm" title="Eliminar gasto">
                        <i class="fa-solid fa-trash text-xs"></i>
                    </button>
                </div>`;
        }

        const transaccionHtml = `
            <li class="group flex items-center justify-between p-3 bg-white shadow-sm rounded-lg border border-gray-100 mb-2 animate-fade-in relative overflow-hidden transition-all hover:border-blue-200 hover:shadow-md">
                <div class="flex items-center gap-3">
                    <div class="${visual.color} p-2 rounded-full w-10 h-10 flex items-center justify-center flex-shrink-0">
                        ${visual.icono}
                    </div>
                    <div>
                        <p class="font-semibold text-gray-800">${tituloLimpio}</p>
                        <p class="text-xs text-gray-500">${fechaVisual}</p>
                    </div>
                </div>
                
                <div class="flex items-center gap-3 flex-shrink-0">
                    ${montoHtml}
                    ${accionesHtml}
                </div>
            </li>`;

        listaTransacciones.insertAdjacentHTML('beforeend', transaccionHtml);
    });

    if (btnVerMas) {
        if (movimientosFiltrados.length > limiteActual) {
            btnVerMas.classList.remove('hidden');
        } else {
            btnVerMas.classList.add('hidden');
        }
    }
}

// ==========================================
// 4. CHAT E INTERACCIÓN CON IA
// ==========================================

function agregarMensaje(texto, esUsuario = false, sugerencias = []) {
    const wrapper = document.createElement('div');
    wrapper.className = `flex items-start gap-2 ${esUsuario ? 'justify-end' : 'justify-start'} animate-fade-in mb-3`;

    if (!esUsuario) {
        const avatar = document.createElement('div');
        avatar.className = 'w-8 h-8 bg-gradient-to-tr from-blue-600 to-indigo-600 rounded-full flex items-center justify-center text-white flex-shrink-0 shadow-md';
        avatar.innerHTML = '<i class="fa-solid fa-robot text-sm"></i>';
        wrapper.appendChild(avatar);
    }

    const columnaContenido = document.createElement('div');
    columnaContenido.className = `flex flex-col ${esUsuario ? 'items-end' : 'items-start'} max-w-[80%]`;

    const burbuja = document.createElement('div');
    burbuja.className = `p-4 rounded-2xl ${esUsuario ? 'bg-blue-600 text-white rounded-tr-none' : 'bg-white text-gray-800 rounded-tl-none border border-gray-100 shadow-sm'}`;

    const lineas = texto.split('\n');
    const lineasNormales = [];
    const lineasAlerta = [];

    if (!esUsuario) {
        lineas.forEach((linea) => {
            if (linea.trim().startsWith('⚠️ Alerta de Presupuesto:')) {
                lineasAlerta.push(linea.trim());
            } else {
                lineasNormales.push(linea);
            }
        });
    } else {
        lineasNormales.push(texto);
    }

    const textoPrincipal = lineasNormales.join('\n').trim();
    if (textoPrincipal) {
        const parrafo = document.createElement('p');
        parrafo.className = 'text-sm whitespace-pre-line';
        parrafo.textContent = textoPrincipal;
        burbuja.appendChild(parrafo);
    }

    lineasAlerta.forEach((alerta) => {
        const esCritica = alerta.includes('Límite superado') || alerta.includes('100%');
        const cajaAlerta = document.createElement('div');
        cajaAlerta.className = `mt-2 p-2.5 rounded-xl border text-xs font-semibold ${
            esCritica
                ? 'bg-red-50 border-red-200 text-red-700'
                : 'bg-amber-50 border-amber-200 text-amber-800'
        }`;
        cajaAlerta.textContent = alerta;
        burbuja.appendChild(cajaAlerta);
    });

    columnaContenido.appendChild(burbuja);

    if (!esUsuario && Array.isArray(sugerencias) && sugerencias.length > 0) {
        const contenedorPildoras = document.createElement('div');
        contenedorPildoras.className = 'chat-sugerencias flex flex-wrap gap-2 mt-2';

        sugerencias.forEach((sugerencia) => {
            if (typeof sugerencia !== 'string' || !sugerencia.trim()) return;

            const boton = document.createElement('button');
            boton.type = 'button';
            boton.className = 'px-3 py-1.5 rounded-full text-xs font-semibold bg-blue-50 text-blue-700 border border-blue-200 hover:bg-blue-600 hover:text-white hover:border-blue-600 transition-colors shadow-sm cursor-pointer';
            boton.textContent = sugerencia.trim();
            boton.addEventListener('click', () => {
                enviarMensaje(sugerencia.trim());
            });
            contenedorPildoras.appendChild(boton);
        });

        if (contenedorPildoras.children.length > 0) {
            columnaContenido.appendChild(contenedorPildoras);
        }
    }

    wrapper.appendChild(columnaContenido);
    chatContainer.appendChild(wrapper);
    chatContainer.scrollTop = chatContainer.scrollHeight;
}

function registrarEnHistorial(role, content, tipo = null) {
    const entrada = { role, content };
    if (tipo) entrada.tipo = tipo;
    historialChat.push(entrada);
    if (historialChat.length > MAX_HISTORIAL_CHAT) {
        historialChat = historialChat.slice(-MAX_HISTORIAL_CHAT);
    }
}

async function enviarMensaje(textoRaw) {
    const texto = textoRaw.trim();
    if (!texto || enviandoMensaje) return;

    enviandoMensaje = true;
    document.querySelectorAll('.chat-sugerencias').forEach((el) => el.remove());

    agregarMensaje(texto, true);
    chatInput.value = '';

    const historialParaEnviar = historialChat.slice(-MAX_HISTORIAL_CHAT);
    registrarEnHistorial('user', texto);

    const divCargando = document.createElement('div');
    divCargando.id = 'indicador-escribiendo';
    divCargando.className = 'flex items-start gap-2 justify-start animate-fade-in mb-3';
    divCargando.innerHTML = `
        <div class="w-8 h-8 bg-gray-200 rounded-full flex items-center justify-center text-gray-500"><i class="fa-solid fa-robot"></i></div>
        <div class="p-4 bg-white rounded-2xl rounded-tl-none border border-gray-100 shadow-sm"><p class="text-sm text-gray-400">Escribiendo...</p></div>
    `;
    chatContainer.appendChild(divCargando);
    chatContainer.scrollTop = chatContainer.scrollHeight;

    try {
        const respuesta = await fetch(`${API_URL}/chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                texto: texto,
                historial: historialParaEnviar
            })
        });

        if (!respuesta.ok) throw new Error(`HTTP ${respuesta.status}`);
        const data = await respuesta.json();

        const indicador = document.getElementById('indicador-escribiendo');
        if (indicador) indicador.remove();

        if (data.tipo === "accion") {
            await cargarDatosIniciales();
        }

        const textoRespuesta = data.respuesta || "Respuesta procesada.";
        const sugerencias = Array.isArray(data.sugerencias) ? data.sugerencias : [];
        const esError = Boolean(data.es_error) || textoRespuesta.startsWith('❌') || textoRespuesta.startsWith('⏳');

        if (esError) {
            if (historialChat.length > 0 && historialChat[historialChat.length - 1].role === 'user') {
                historialChat.pop();
            }
        } else {
            registrarEnHistorial('assistant', textoRespuesta, data.tipo || null);
        }

        agregarMensaje(textoRespuesta, false, sugerencias);

    } catch (error) {
        const indicador = document.getElementById('indicador-escribiendo');
        if (indicador) indicador.remove();
        if (historialChat.length > 0 && historialChat[historialChat.length - 1].role === 'user') {
            historialChat.pop();
        }
        agregarMensaje("Hubo un error al conectar con el servidor.", false);
        console.error("Error:", error);
    } finally {
        enviandoMensaje = false;
    }
}

chatForm.addEventListener('submit', (e) => {
    e.preventDefault();
    enviarMensaje(chatInput.value);
});

// ==========================================
// 5. EVENTOS DE BOTONES Y CALENDARIO
// ==========================================

if (btnVerMas) {
    btnVerMas.addEventListener('click', () => {
        limiteActual += 7;
        actualizarDashboard();
    });
}

if (inputCalendario) {
    inputCalendario.value = fechaFiltroActiva;
    actualizarTextoFechaDisplay(fechaFiltroActiva);

    inputCalendario.addEventListener('change', (e) => {
        fechaFiltroActiva = e.target.value;
        actualizarTextoFechaDisplay(fechaFiltroActiva);
        limiteActual = 7;
        actualizarDashboard();
    });
}

if (btnAgregarFondos) {
    btnAgregarFondos.addEventListener('click', async () => {
        const montoStr = prompt("¿Cuánto dinero deseas ingresar a tu presupuesto?");
        if (montoStr === null || montoStr.trim() === "") return;
        
        const monto = parseFloat(montoStr);
        if (isNaN(monto) || monto <= 0) {
            alert("Por favor ingresa una cantidad válida.");
            return;
        }

        try {
            const respuesta = await fetch(`${API_URL}/ingresos`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ monto: monto })
            });
            const data = await respuesta.json();
            
            if (data.nuevo_presupuesto !== undefined) {
                presupuestoTotal = data.nuevo_presupuesto;
                await cargarDatosIniciales();
                alert(`¡Ingreso registrado! Nuevo presupuesto disponible calculado.`);
            }
        } catch (error) {
            console.error("Error al registrar ingreso:", error);
            alert("Error al guardar el ingreso en la base de datos.");
        }
    });
}

// ==========================================
// 6. FUNCIONES GLOBALES (Borrar y Editar Gastos)
// ==========================================

window.borrarGasto = async function(id) {
    if (!id) return;

    if (confirm("¿Estás seguro de que deseas eliminar este gasto de tu historial?")) {
        try {
            const respuesta = await fetch(`${API_URL}/gastos/${id}`, { method: 'DELETE' });
            if (!respuesta.ok) throw new Error(`Status: ${respuesta.status}`);
            await cargarDatosIniciales(); 
        } catch(error) {
            console.error("Error al borrar:", error);
            alert("No se pudo eliminar el gasto.");
        }
    }
};

window.editarGasto = async function(id, montoActual) {
    if (!id) return;

    const nuevoMontoStr = prompt("Corrige el monto de este gasto:", montoActual);
    if (nuevoMontoStr === null || nuevoMontoStr.trim() === "") return;
    
    const nuevoMonto = parseFloat(nuevoMontoStr);
    if (isNaN(nuevoMonto) || nuevoMonto <= 0) {
        alert("Ingresa un monto válido.");
        return;
    }

    try {
        const respuesta = await fetch(`${API_URL}/gastos/${id}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ monto: nuevoMonto })
        });
        if (!respuesta.ok) throw new Error(`Status: ${respuesta.status}`);
        await cargarDatosIniciales(); 
    } catch(error) {
        console.error("Error al editar:", error);
        alert("No se pudo actualizar el gasto.");
    }
};

// ==========================================
// 7. MODAL DE SUSCRIPCIONES
// ==========================================

window.abrirModalSuscripciones = function() {
    const modal = document.getElementById('modal-suscripciones');
    const ul = document.getElementById('lista-suscripciones-modal');
    if (!modal || !ul) return;

    ul.innerHTML = '';
    
    if (listaSuscripciones.length === 0) {
        ul.innerHTML = '<p class="text-center text-gray-500 text-sm py-4">No tienes suscripciones ni gastos fijos detectados.</p>';
    } else {
        listaSuscripciones.forEach(subs => {
            ul.insertAdjacentHTML('beforeend', `
                <li class="group relative flex justify-between items-center p-3 bg-purple-50 rounded-lg border border-purple-100 hover:border-purple-300 transition-all">
                    <span class="font-semibold text-purple-900 capitalize">${subs.nombre}</span>
                    
                    <div class="flex items-center gap-3">
                        <span class="font-bold text-gray-900 transition-all group-hover:mr-10">$${subs.monto.toFixed(2)}</span>
                        
                        <button onclick="event.stopPropagation(); borrarSuscripcion(${subs.id})" class="absolute right-3 opacity-0 group-hover:opacity-100 text-red-500 hover:text-white hover:bg-red-500 bg-red-50 w-8 h-8 rounded-full flex items-center justify-center transition-all shadow-sm" title="Eliminar suscripción">
                            <i class="fa-solid fa-trash text-xs"></i>
                        </button> 
                    </div>
                </li>
            `);
        });
    }
    
    modal.classList.remove('hidden');
    modal.classList.add('flex');
};

window.cerrarModalSuscripciones = function() {
    const modal = document.getElementById('modal-suscripciones');
    if (modal) {
        modal.classList.add('hidden');
        modal.classList.remove('flex');
    }
};

window.borrarSuscripcion = async function(id) {
    if (confirm("¿Deseas eliminar este gasto fijo/suscripción?")) {
        try {
            const respuesta = await fetch(`${API_URL}/suscripciones/${id}`, { method: 'DELETE' });
            if (!respuesta.ok) throw new Error(`Error: ${respuesta.status}`);

            await cargarDatosIniciales(); 
            abrirModalSuscripciones(); 
        } catch(error) {
            console.error("Error al borrar suscripción:", error);
            alert("No se pudo eliminar.");
        }
    }
};

// ==========================================
// 8. LÓGICA Y RENDERIZADO DE METAS DE AHORRO
// ==========================================

function renderizarMetas() {
    const contenedor = document.getElementById('lista-metas');
    if (!contenedor) return;
    contenedor.innerHTML = '';

    if (listaMetas.length === 0) {
        contenedor.innerHTML = '<p class="text-center text-gray-400 text-xs py-2">No tienes metas activas. ¡Crea una!</p>';
        return;
    }

    listaMetas.forEach(meta => {
        const porcentaje = Math.min(100, (meta.monto_actual / meta.monto_objetivo) * 100);
        
        contenedor.insertAdjacentHTML('beforeend', `
            <div class="bg-white p-3 rounded-xl border border-gray-100 shadow-sm space-y-1.5 relative group">
                <div class="flex justify-between items-center text-xs">
                    <span class="font-bold text-gray-800">${meta.nombre}</span>
                    <span class="font-semibold text-blue-600">$${meta.monto_actual.toFixed(0)} / $${meta.monto_objetivo.toFixed(0)}</span>
                </div>
                
                <!-- Barra de Progreso -->
                <div class="w-full bg-gray-100 h-2 rounded-full overflow-hidden">
                    <div class="bg-blue-500 h-full rounded-full transition-all duration-500" style="width: ${porcentaje}%"></div>
                </div>

                <div class="flex justify-between items-center text-[10px] text-gray-400 pt-0.5">
                    <span>${porcentaje.toFixed(0)}% completado</span>
                    <div class="flex gap-2">
                        <button onclick="abonarAMeta(${meta.id})" class="text-blue-600 font-bold hover:underline">+ Abonar</button>
                        <button onclick="borrarMeta(${meta.id})" class="text-red-400 hover:text-red-600"><i class="fa-solid fa-trash"></i></button>
                    </div>
                </div>
            </div>
        `);
    });
}

window.crearNuevaMeta = async function() {
    const nombre = prompt("Nombre de la meta (ej. Fondo de Emergencia, Viaje):");
    if (!nombre) return;
    const montoStr = prompt("¿Cuánto dinero quieres juntar?");
    const monto = parseFloat(montoStr);
    if (isNaN(monto) || monto <= 0) return;

    try {
        await fetch(`${API_URL}/metas`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ nombre: nombre, monto_objetivo: monto })
        });
        await cargarDatosIniciales();
    } catch (error) {
        console.error("Error al crear meta:", error);
    }
};

window.abonarAMeta = async function(id) {
    const montoStr = prompt("¿Cuánto dinero deseas apartar para esta meta?");
    const monto = parseFloat(montoStr);
    if (isNaN(monto) || monto <= 0) return;

    try {
        await fetch(`${API_URL}/metas/${id}/abonar`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ monto: monto })
        });
        await cargarDatosIniciales();
    } catch (error) {
        console.error("Error al abonar a meta:", error);
    }
};

window.borrarMeta = async function(id) {
    if (confirm("¿Deseas eliminar esta meta de ahorro?")) {
        try {
            await fetch(`${API_URL}/metas/${id}`, { method: 'DELETE' });
            await cargarDatosIniciales();
        } catch (error) {
            console.error("Error al borrar meta:", error);
        }
    }
};

// ==========================================
// 9. INICIALIZACIÓN AUTOMÁTICA
// ==========================================
document.addEventListener('DOMContentLoaded', () => {
    cargarDatosIniciales();
});