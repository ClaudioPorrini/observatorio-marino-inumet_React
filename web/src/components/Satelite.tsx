import { useEffect, useMemo, useRef, useState } from 'react'
import { MAX_SERIES, PALETA_SERIES } from '../colores'
import { DIAS_ATRASADO_SAT } from '../config'
import { dibujarBarra } from '../escala'
import { diasDesde, formatoDia } from '../format'
import type { EscaneoGoes, IndiceSatelite, Limites, ProductoMur } from '../types'
import { useIndiceSatelite } from '../useIndiceSatelite'
import { usePuntos } from '../usePuntos'
import MapaSatelital, { urlSatelite, type Capa, type Marcador } from './MapaSatelital'
import SeriesCosteras from './SeriesCosteras'

// Puntos con los que arranca la comparación: estuario → bahía/océano → límite con Brasil.
const PUNTOS_INICIALES = ['colonia', 'pde_brava', 'barra_chuy']

type Producto = 'sst' | 'anom' | 'modis' | 'viirs' | 'frente' | 'frente_goes'

const PRODUCTOS: { id: Producto; texto: string }[] = [
  { id: 'sst', texto: 'Temperatura superficial del mar (MUR)' },
  { id: 'anom', texto: 'Anomalía de TSM (MUR)' },
  { id: 'modis', texto: 'Color real MODIS Aqua' },
  { id: 'viirs', texto: 'Color real VIIRS' },
  { id: 'frente', texto: 'Frente de turbidez MODIS (diario)' },
  { id: 'frente_goes', texto: 'Frente de turbidez GOES (cada hora, experimental)' },
]

const NOMBRE_SAT = { aqua: 'MODIS Aqua', terra: 'MODIS Terra' } as const
const NOMBRE_CALIDAD = { clear: 'despejado', cloudy: 'con nubes' } as const
const NOMBRE_GOES = { goes16: 'GOES-16', goes19: 'GOES-19' } as const
const CALIDAD_GOES = { clear: 'despejado', cloudy: 'con nubes', sin_frente: 'sin frente detectado' } as const

/** "14:00" UTC de una fecha → "11:00" hora de Uruguay. */
function horaUruguay(fecha: string, hora: string): string {
  const d = new Date(`${fecha}T${hora}:00Z`)
  return d.toLocaleTimeString('es-UY', { hour: '2-digit', minute: '2-digit', timeZone: 'America/Montevideo' })
}

/** Barra de colores con el rango de la escala (dibujada en canvas). */
function Leyenda({ producto }: { producto: ProductoMur }) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    if (ref.current) dibujarBarra(ref.current, producto.stops)
  }, [producto])
  const marcas = producto.stops.filter((_, i) => i % 2 === 0)
  return (
    <div className="leyenda">
      <canvas ref={ref} width={256} height={14} aria-hidden="true" />
      <div className="leyenda-marcas">
        {marcas.map(([v]) => (
          <span key={v}>{v}</span>
        ))}
        <span className="unidad">{producto.unidad}</span>
      </div>
    </div>
  )
}

function AvisoEdad({ fecha }: { fecha: string }) {
  const dias = diasDesde(fecha)
  if (!Number.isFinite(dias) || dias <= DIAS_ATRASADO_SAT) return null
  return (
    <p className="aviso atencion" role="status">
      Atrasado: la imagen más reciente de este producto es de hace {dias} días ({formatoDia(fecha)}).
    </p>
  )
}

function Panel({ indice }: { indice: IndiceSatelite }) {
  const [producto, setProducto] = useState<Producto>('sst')
  const [elegidas, setElegidas] = useState<Partial<Record<Producto, string>>>({})
  const [opacidad, setOpacidad] = useState(0.85)
  const estadoPuntos = usePuntos(indice.puntos?.archivo ?? null)
  const datosPuntos = estadoPuntos.tipo === 'listo' ? estadoPuntos.puntos : null

  // Puntos elegidos, cada uno con su color fijo (posición en la paleta). Al sacar uno, los demás
  // no cambian de color; el nuevo toma el primer color libre.
  const [elegidos, setElegidos] = useState<{ id: string; color: string }[] | null>(null)
  const seleccion = useMemo(() => {
    if (elegidos) return elegidos
    const ids = datosPuntos?.puntos.map((p) => p.id) ?? []
    const iniciales = PUNTOS_INICIALES.filter((id) => ids.includes(id))
    return (iniciales.length ? iniciales : ids.slice(0, 3)).map((id, i) => ({ id, color: PALETA_SERIES[i] as string }))
  }, [elegidos, datosPuntos])
  const colorDe = (id: string) => seleccion.find((s) => s.id === id)?.color ?? null
  const [rechazado, setRechazado] = useState(false) // quiso sumar un punto con la lista llena
  const alternar = (id: string) => {
    setRechazado(false)
    if (colorDe(id)) return setElegidos(seleccion.filter((s) => s.id !== id))
    if (seleccion.length >= MAX_SERIES) return setRechazado(true) // aviso visible, también al hacer clic en el mapa
    const libre = PALETA_SERIES.find((c) => !seleccion.some((s) => s.color === c)) as string
    setElegidos([...seleccion, { id, color: libre }])
  }
  const marcadores: Marcador[] = useMemo(
    () =>
      (datosPuntos?.puntos ?? []).map((p) => ({
        id: p.id,
        nombre: p.nombre,
        lat: p.lat,
        lon: p.lon,
        color: seleccion.find((s) => s.id === p.id)?.color ?? null,
      })),
    [datosPuntos, seleccion],
  )

  const p = indice.productos
  // Fechas del producto activo (la primera es la más reciente).
  const fechas: string[] = useMemo(() => {
    if (producto === 'frente') return [...new Set(p.frente.fechas.map((f) => f.fecha))]
    if (producto === 'frente_goes') return [...new Set((p.frente_goes?.fechas ?? []).map((f) => f.fecha))]
    return p[producto].fechas.map((f) => f.fecha)
  }, [producto, p])
  const esFrente = producto === 'frente' || producto === 'frente_goes'
  // GOES solo aparece en la lista si el índice lo trae (exportador nuevo)
  const productosVisibles = PRODUCTOS.filter((x) => x.id !== 'frente_goes' || p.frente_goes)
  const fecha = elegidas[producto] && fechas.includes(elegidas[producto]) ? elegidas[producto] : fechas[0]

  // Encuadre inicial: el de la imagen más reciente de SST (todos los productos cubren la misma región).
  const vista: Limites = p.sst.fechas[0]?.limites ?? p.modis.limites

  const capa: Capa | null = useMemo(() => {
    if (!fecha) return null
    if (producto === 'sst' || producto === 'anom') {
      const prod = p[producto]
      const f = prod.fechas.find((x) => x.fecha === fecha)
      return f
        ? { url: urlSatelite(f.png), limites: f.limites, mur: { clave: producto, producto: prod, fecha: f } }
        : null
    }
    if (producto === 'modis' || producto === 'viirs') {
      const f = p[producto].fechas.find((x) => x.fecha === fecha)
      return f ? { url: urlSatelite(f.archivo), limites: p[producto].limites, mur: null } : null
    }
    return null
  }, [producto, fecha, p])

  const mur = producto === 'sst' || producto === 'anom' ? p[producto] : null

  return (
    <section>
      <div className="controles">
        <label>
          Producto
          <select value={producto} onChange={(e) => setProducto(e.target.value as Producto)}>
            {productosVisibles.map((x) => (
              <option key={x.id} value={x.id}>
                {x.texto}
              </option>
            ))}
          </select>
        </label>
        <label>
          Fecha (UTC)
          <select
            value={fecha ?? ''}
            disabled={fechas.length === 0}
            onChange={(e) => setElegidas({ ...elegidas, [producto]: e.target.value })}
          >
            {fechas.map((f) => (
              <option key={f} value={f}>
                {formatoDia(f)}
              </option>
            ))}
          </select>
        </label>
        {!esFrente && (
          <label>
            Opacidad
            <input
              type="range"
              min={0.2}
              max={1}
              step={0.05}
              value={opacidad}
              onChange={(e) => setOpacidad(Number(e.target.value))}
            />
          </label>
        )}
      </div>

      {fechas.length === 0 && <p className="aviso">No hay imágenes disponibles para este producto.</p>}
      {fecha && fechas[0] === fecha && <AvisoEdad fecha={fecha} />}

      {producto === 'frente' ? (
        <Frente indice={indice} fecha={fecha} />
      ) : producto === 'frente_goes' ? (
        <FrenteGoes indice={indice} fecha={fecha} />
      ) : (
        <>
          {/* El mapa se mantiene montado al cambiar de producto: conserva zoom y posición. */}
          {capa ? (
            <MapaSatelital
              capa={capa}
              opacidad={opacidad}
              vista={vista}
              marcadores={marcadores}
              onMarcador={alternar}
            />
          ) : (
            fechas.length > 0 && <p className="aviso">Sin imagen para esta fecha.</p>
          )}
          {mur && <Leyenda producto={mur} />}
          <p className="nota">
            {mur
              ? 'Hacé clic en el mapa para leer el valor en ese punto (celdas de ~2 km). Fuente: MUR-GHRSST, NASA.'
              : 'Imagen de color real. Fuente: NASA GIBS.'}
          </p>
        </>
      )}

      {estadoPuntos.tipo === 'error' && (
        <p className="aviso error" role="alert">
          No se pudieron cargar las series costeras. {estadoPuntos.mensaje}
        </p>
      )}
      {datosPuntos && (
        <SeriesCosteras
          datos={datosPuntos}
          colorDe={colorDe}
          onAlternar={alternar}
          rechazado={rechazado}
          fechaMarca={fecha}
        />
      )}
    </section>
  )
}

function Frente({ indice, fecha }: { indice: IndiceSatelite; fecha: string | undefined }) {
  const delDia = indice.productos.frente.fechas.filter((f) => f.fecha === fecha)
  const [clave, setClave] = useState<string>('')
  const item = delDia.find((f) => f.archivo === clave) ?? delDia[0]
  if (!item) return <p className="aviso">Sin imágenes para esta fecha.</p>
  const descripcion = `Frente de turbidez, ${NOMBRE_SAT[item.satelite]}, ${formatoDia(item.fecha)} (${NOMBRE_CALIDAD[item.calidad]})`
  return (
    <div className="frente">
      {delDia.length > 1 && (
        <div className="controles">
          <label>
            Imagen
            <select value={item.archivo} onChange={(e) => setClave(e.target.value)}>
              {delDia.map((f) => (
                <option key={f.archivo} value={f.archivo}>
                  {NOMBRE_SAT[f.satelite]} · {NOMBRE_CALIDAD[f.calidad]}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}
      <img src={urlSatelite(item.archivo)} alt={descripcion} />
      <p className="nota">{descripcion}. Imagen sin georreferenciar.</p>
    </div>
  )
}

const LOOP_HORAS = 24 // ventana del loop, contada desde el último escaneo disponible
const LOOP_PASO_MS = 900 // tiempo en pantalla de cada cuadro

const instante = (f: EscaneoGoes): number => Date.parse(`${f.fecha}T${f.hora}:00Z`)

/** Escaneos de las LOOP_HORAS previas al último disponible, del más viejo al más nuevo.
 *  Se cuenta desde el último escaneo (no desde "ahora"): si el pipeline se atrasa, el loop
 *  sigue mostrando un día completo y el aviso de "atrasado" informa la demora. */
function cuadrosLoop(todos: EscaneoGoes[]): EscaneoGoes[] {
  if (todos.length === 0) return []
  const ultimo = Math.max(...todos.map(instante))
  const desde = ultimo - LOOP_HORAS * 3_600_000
  return todos.filter((f) => instante(f) > desde).sort((a, b) => instante(a) - instante(b))
}

const prefiereMenosMovimiento = (): boolean =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true

function describir(f: EscaneoGoes): string {
  return (
    `Frente de turbidez, ${NOMBRE_GOES[f.satelite]}, ${formatoDia(f.fecha)} ` +
    `${f.hora} UTC (${horaUruguay(f.fecha, f.hora)} hora de Uruguay), ${CALIDAD_GOES[f.calidad]}`
  )
}

function FrenteGoes({ indice, fecha }: { indice: IndiceSatelite; fecha: string | undefined }) {
  // El índice viene del más nuevo al más viejo: el primero del día es el último escaneo.
  const todos = useMemo(() => indice.productos.frente_goes?.fechas ?? [], [indice])
  const delDia = todos.filter((f) => f.fecha === fecha)
  const cuadros = useMemo(() => cuadrosLoop(todos), [todos])

  const [clave, setClave] = useState<string>('')
  const [enLoop, setEnLoop] = useState(false)
  const [reproduciendo, setReproduciendo] = useState(false)
  const [cuadro, setCuadro] = useState(0)
  const loop = enLoop && cuadros.length > 0

  // Avance automático
  useEffect(() => {
    if (!loop || !reproduciendo || cuadros.length < 2) return
    const id = window.setInterval(() => setCuadro((c) => (c + 1) % cuadros.length), LOOP_PASO_MS)
    return () => window.clearInterval(id)
  }, [loop, reproduciendo, cuadros.length])

  // Precarga: al entrar al loop el navegador baja todos los cuadros una vez (sin parpadeo)
  useEffect(() => {
    if (!loop) return
    for (const f of cuadros) {
      const im = new Image()
      im.src = urlSatelite(f.archivo)
    }
  }, [loop, cuadros])

  const entrarLoop = () => {
    setCuadro(0)
    setEnLoop(true)
    setReproduciendo(!prefiereMenosMovimiento())
  }
  const salirLoop = () => {
    setEnLoop(false)
    setReproduciendo(false)
  }

  const i = Math.min(cuadro, Math.max(cuadros.length - 1, 0))
  const item = loop ? cuadros[i] : (delDia.find((f) => f.archivo === clave) ?? delDia[0])

  const selectorModo = (
    <div className="ventanas" role="group" aria-label="Modo de visualización">
      <button type="button" aria-pressed={!loop} onClick={salirLoop}>
        Escaneo
      </button>
      <button type="button" aria-pressed={loop} disabled={cuadros.length < 2} onClick={entrarLoop}>
        Últimas {LOOP_HORAS} h
      </button>
    </div>
  )

  if (!item) {
    return (
      <div className="frente">
        <div className="controles">{selectorModo}</div>
        <p className="aviso">Sin escaneos GOES para esta fecha.</p>
      </div>
    )
  }

  const descripcion = describir(item)
  return (
    <div className="frente">
      <div className="controles">
        {selectorModo}
        {!loop && delDia.length > 1 && (
          <label>
            Escaneo
            <select value={item.archivo} onChange={(e) => setClave(e.target.value)}>
              {delDia.map((f) => (
                <option key={f.archivo} value={f.archivo}>
                  {f.hora} UTC ({horaUruguay(f.fecha, f.hora)} UY) · {CALIDAD_GOES[f.calidad]}
                </option>
              ))}
            </select>
          </label>
        )}
        {loop && (
          <>
            <div className="ventanas" role="group" aria-label="Reproducción">
              <button type="button" aria-pressed={reproduciendo} onClick={() => setReproduciendo((r) => !r)}>
                {reproduciendo ? 'Pausa' : 'Reproducir'}
              </button>
            </div>
            <label>
              Cuadro {i + 1} de {cuadros.length}
              <input
                type="range"
                min={0}
                max={cuadros.length - 1}
                step={1}
                value={i}
                aria-valuetext={`${formatoDia(item.fecha)} ${item.hora} UTC`}
                onChange={(e) => {
                  setReproduciendo(false)
                  setCuadro(Number(e.target.value))
                }}
              />
            </label>
          </>
        )}
      </div>
      <img src={urlSatelite(item.archivo)} alt={descripcion} />
      <p className="nota">
        {loop
          ? `Loop de las últimas ${LOOP_HORAS} h con escaneo (${cuadros.length} cuadros, solo de día). ${descripcion}.`
          : `${descripcion}.`}{' '}
        Experimental: un escaneo por hora durante el día, imagen sin georreferenciar. Fuente: NOAA GOES-East.
      </p>
    </div>
  )
}

export default function Satelite() {
  const estado = useIndiceSatelite()
  return (
    <>
      {estado.tipo === 'cargando' && <p className="aviso">Cargando productos satelitales…</p>}
      {estado.tipo === 'error' && (
        <p className="aviso error" role="alert">
          No se pudieron cargar los productos satelitales. {estado.mensaje}
        </p>
      )}
      {estado.tipo === 'listo' && <Panel indice={estado.indice} />}
    </>
  )
}
