import { useState } from 'react'
import { HORAS_ATRASADO } from '../config'
import {
  cardinal,
  edadHoras,
  formatoFecha,
  formatoHoraUruguay,
  formatoNumero,
  formatoValor,
  fuerzaViento,
  nombreCorto,
  textoEdad,
} from '../format'
import type { Estacion, EstacionesJson, UltimoValor } from '../types'
import { useSerie } from '../useSerie'
import Flecha from './Flecha'
import GraficoSerie from './GraficoSerie'
import MapaEstaciones from './MapaEstaciones'

// Orden preferido de columnas; las variables que no estén acá van al final.
const ORDEN: readonly string[] = [
  'air_temperature',
  'relative_humidity',
  'pressure',
  'wind_speed',
  'wind_direction',
  'precipitation',
]

const posicion = (v: string) => {
  const i = ORDEN.indexOf(v)
  return i === -1 ? ORDEN.length : i
}

interface Columna {
  variable: string
  label: string
  unit: string | null
}

/** Unión de las variables que aparecen en alguna estación (no se fija una lista a mano). */
function columnasDe(estaciones: Estacion[]): Columna[] {
  const vistas = new Map<string, Columna>()
  for (const e of estaciones) {
    for (const [variable, u] of Object.entries(e.latest)) {
      if (!vistas.has(variable)) vistas.set(variable, { variable, label: u.label, unit: u.unit })
    }
  }
  return [...vistas.values()].sort(
    (a, b) => posicion(a.variable) - posicion(b.variable) || a.variable.localeCompare(b.variable),
  )
}

// Una celda de la tabla. `props` = parámetros que recibe el componente desde su padre.
function Celda({ variable, valor }: { variable: string; valor: UltimoValor | undefined }) {
  if (!valor) return <td className="vacio">—</td>

  const horas = edadHoras(valor.time)
  const atrasado = !(horas <= HORAS_ATRASADO) // una fecha inválida (NaN) también cuenta como atrasada

  return (
    <td className={atrasado ? 'atrasado' : undefined} title={`Medido: ${formatoFecha(valor.time)}`}>
      <span className="valor">{formatoNumero(valor.value)}</span>
      {variable === 'wind_direction' && <span className="rumbo"> {cardinal(valor.value)}</span>}
      {/* El atraso se indica con texto, no solo con color. */}
      {atrasado && <span className="edad">{textoEdad(horas)}</span>}
    </td>
  )
}

// Gráficos que se ven de entrada (el de viento lleva las flechas de dirección); el resto va plegado.
const PRINCIPALES: readonly string[] = ['air_temperature', 'wind_speed', 'pressure', 'precipitation']

const VENTANAS = [
  { dias: 7, texto: '7 días' },
  { dias: 30, texto: '30 días' },
  { dias: 183, texto: '6 meses' },
] as const

/** Gráficos de la estación elegida. */
function Detalle({ estacion }: { estacion: Estacion }) {
  const [dias, setDias] = useState<number>(7)
  const estado = useSerie(estacion.station_id, estacion.last_time !== null)
  // "hasta" es AHORA, no el último dato: si una variable dejó de llegar, el hueco se ve.
  const hasta = Math.floor(Date.now() / 3_600_000) * 3600 + 3600
  const desde = hasta - dias * 86_400

  return (
    <section className="detalle tarjeta" aria-labelledby="detalle-titulo">
      <div className="detalle-cabecera">
        <h2 id="detalle-titulo">Cómo vino cambiando en {nombreCorto(estacion.name)}</h2>
        <div className="ventanas" role="group" aria-label="Período de los gráficos">
          {VENTANAS.map((v) => (
            <button key={v.dias} type="button" aria-pressed={dias === v.dias} onClick={() => setDias(v.dias)}>
              {v.texto}
            </button>
          ))}
        </div>
      </div>

      {estado.tipo === 'sin_datos' && (
        <p className="aviso">Esta estación no tiene mediciones en los últimos 6 meses.</p>
      )}
      {estado.tipo === 'cargando' && <p className="aviso">Cargando series…</p>}
      {estado.tipo === 'error' && (
        <p className="aviso error" role="alert">
          {estado.mensaje}
        </p>
      )}
      {estado.tipo === 'listo' && (
        <>
          <div className="graficos">
            {PRINCIPALES.map((variable) => {
              const serie = estado.serie.variables[variable]
              if (!serie) return null
              return (
                <GraficoSerie
                  key={variable}
                  variable={variable}
                  serie={serie}
                  desde={desde}
                  hasta={hasta}
                  direccion={variable === 'wind_speed' ? estado.serie.variables.wind_direction : undefined}
                />
              )
            })}
          </div>
          <details className="mas-variables">
            <summary>Más variables (uso técnico)</summary>
            <div className="graficos">
              {Object.entries(estado.serie.variables)
                .filter(([variable]) => !PRINCIPALES.includes(variable))
                .sort(([a], [b]) => posicion(a) - posicion(b) || a.localeCompare(b))
                .map(([variable, serie]) => (
                  <GraficoSerie key={variable} variable={variable} serie={serie} desde={desde} hasta={hasta} />
                ))}
            </div>
          </details>
        </>
      )}
      <p className="nota">
        Valores horarios, horas en UTC. Pasá el cursor (o el dedo) sobre un gráfico para leer el valor.
      </p>
    </section>
  )
}

/** Último valor de una variable, o null si falta o está atrasado (no se muestra como actual). */
function vigente(e: Estacion, variable: string): UltimoValor | null {
  const u = e.latest[variable]
  if (!u) return null
  return edadHoras(u.time) <= HORAS_ATRASADO ? u : null
}

/** "El viento ahora": una tarjeta por estación, de oeste a este. Elegir una abre su detalle. */
function VientoAhora({
  estaciones,
  elegida,
  onElegir,
}: {
  estaciones: Estacion[]
  elegida: string | null
  onElegir: (id: string) => void
}) {
  return (
    <div className="viento-ahora" role="group" aria-label="Estación">
      {estaciones.map((e) => {
        const vel = vigente(e, 'wind_speed')
        const dir = vigente(e, 'wind_direction')
        return (
          <button
            key={e.station_id}
            type="button"
            className="viento-tarjeta"
            aria-pressed={e.station_id === elegida}
            onClick={() => onElegir(e.station_id)}
          >
            <span className="viento-nombre">{nombreCorto(e.name)}</span>
            {dir ? <Flecha desde={dir.value} tam={38} /> : <span className="viento-sin">—</span>}
            <span className="viento-vel">{vel ? `${formatoValor(vel.value, 0)} km/h` : 'sin dato'}</span>
            <span className="viento-de">{dir ? `del ${cardinal(dir.value)}` : e.last_time ? 'atrasado' : 'sin datos'}</span>
          </button>
        )
      })}
    </div>
  )
}

function Mosaico({ titulo, valor, children }: { titulo: string; valor: string; children?: React.ReactNode }) {
  return (
    <div className="mosaico">
      <div className="mosaico-titulo">{titulo}</div>
      <div className="mosaico-valor">
        {children}
        {valor}
      </div>
    </div>
  )
}

/** Ficha de la estación elegida: el dato principal en grande y el resto en mosaicos. */
function Ficha({ estacion }: { estacion: Estacion }) {
  const temp = vigente(estacion, 'air_temperature')
  const vel = vigente(estacion, 'wind_speed')
  const dir = vigente(estacion, 'wind_direction')
  const max = vigente(estacion, 'wind_speed_max_hour')
  const hum = vigente(estacion, 'relative_humidity')
  const pres = vigente(estacion, 'pressure')
  const horas = estacion.last_time ? edadHoras(estacion.last_time) : NaN
  const alDia = horas <= HORAS_ATRASADO

  const frase = vel ? `${fuerzaViento(vel.value)}${dir && vel.value >= 6 ? ` del ${cardinal(dir.value)}` : ''}` : 'Sin dato de viento'
  const detalle = vel
    ? `Sopla a ${formatoValor(vel.value, 0)} km/h${max ? `, con máximos de ${formatoValor(max.value, 0)} km/h en la última hora` : ''}.`
    : ''

  return (
    <section className="ficha" aria-label={`Ahora en ${nombreCorto(estacion.name)}`}>
      <div className="tarjeta-oscura" aria-live="polite">
        <div className="oscura-sobre">Temperatura del aire · {nombreCorto(estacion.name)}</div>
        <div className="oscura-cifra">
          {temp ? formatoValor(temp.value, 1) : '—'}
          <span className="oscura-unidad"> °C</span>
        </div>
        <div className="oscura-frase">
          {dir && vel && <Flecha desde={dir.value} tam={32} className="flecha-clara" />}
          {frase}
        </div>
        {detalle && <div className="oscura-detalle">{detalle}</div>}
        <div className="oscura-pie">
          {estacion.last_time
            ? `Medido el ${formatoHoraUruguay(estacion.last_time)} (hora de Uruguay) · ${alDia ? 'dato al día' : `atrasado, ${textoEdad(horas)}`}`
            : 'Sin datos recientes'}
        </div>
      </div>
      <div className="mosaicos">
        <Mosaico titulo="Viento" valor={vel ? `${formatoValor(vel.value, 0)} km/h` : '—'}>
          {dir && vel && <Flecha desde={dir.value} tam={28} />}
        </Mosaico>
        <Mosaico titulo="Viene del" valor={dir ? `${cardinal(dir.value)} ${formatoValor(dir.value, 0)}°` : '—'} />
        <Mosaico titulo="Máximo en la última hora" valor={max ? `${formatoValor(max.value, 0)} km/h` : '—'} />
        <Mosaico titulo="Humedad" valor={hum ? `${formatoValor(hum.value, 0)} %` : '—'} />
        <Mosaico titulo="Presión" valor={pres ? `${formatoValor(pres.value, 0)} hPa` : '—'} />
      </div>
    </section>
  )
}

const COMO_LEER: readonly [string, string][] = [
  [
    'La flecha del viento',
    'Apunta hacia donde va el viento. El texto dice de dónde viene: “del NNO” es viento que llega desde el nor-noroeste.',
  ],
  [
    'Dato al día o atrasado',
    `Si el último dato tiene más de ${HORAS_ATRASADO} horas no se muestra como actual: figura como atrasado.`,
  ],
  ['Unidades y hora', 'El viento va en km/h. Las tarjetas usan la hora de Uruguay; los gráficos y la tabla, UTC.'],
  [
    'Medido y visto desde el satélite',
    'Acá está lo que se mide en tierra. La temperatura del agua sale del satélite y está en la pestaña Satélite.',
  ],
]

export default function Observaciones({ datos }: { datos: EstacionesJson }) {
  const columnas = columnasDe(datos.stations)
  // Arranca con la primera estación que tiene datos, para que los gráficos se vean de entrada.
  const [elegida, setElegida] = useState<string | null>(
    () => datos.stations.find((e) => e.last_time !== null)?.station_id ?? null,
  )
  const estacion = datos.stations.find((e) => e.station_id === elegida)

  if (datos.stations.length === 0) {
    return <p className="aviso">No hay estaciones publicables: ninguna institución está autorizada.</p>
  }

  // De oeste a este, como se recorre la costa (sin coordenadas: al final).
  const ordenadas = [...datos.stations].sort((x, y) => (x.lon ?? 999) - (y.lon ?? 999))

  return (
    <>
      <div className="titulo-seccion">
        <h2 className="titulo-grande">Lo que miden las estaciones de la costa</h2>
        <p className="nota">
          {datos.stations.length} estaciones automáticas, de oeste a este. Tocá una para ver el detalle.
        </p>
      </div>

      <section className="bloque">
        <h3>El viento ahora</h3>
        <VientoAhora estaciones={ordenadas} elegida={elegida} onElegir={setElegida} />
        <p className="nota">La flecha apunta hacia donde va el viento.</p>
      </section>

      {estacion && <Ficha estacion={estacion} />}
      {estacion && <Detalle estacion={estacion} />}

      <section className="bloque">
        <h3>Dónde están</h3>
        <MapaEstaciones estaciones={datos.stations} seleccionada={elegida} onSeleccionar={setElegida} />
        <details className="tarjeta opciones">
          <summary>Tabla con todas las variables (uso técnico)</summary>
          <p className="nota">
            Último valor medido. Fondo amarillo: más de {HORAS_ATRASADO} h de antigüedad; pasá el cursor sobre un
            valor para ver cuándo se midió.
          </p>
        <div className="tabla-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">Estación</th>
                  {columnas.map((c) => (
                    <th scope="col" key={c.variable}>
                      {c.label}
                      {c.unit && <span className="unidad"> ({c.unit})</span>}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {datos.stations.map((e) => (
                  <tr key={e.station_id} className={e.station_id === elegida ? 'seleccionada' : undefined}>
                    <th scope="row">
                      <button
                        type="button"
                        className="estacion"
                        aria-pressed={e.station_id === elegida}
                        onClick={() => setElegida(e.station_id)}
                      >
                        {e.name}
                      </button>
                      <span className="inst">
                        {e.institution}
                        {e.last_time === null && ' · sin datos recientes'}
                      </span>
                    </th>
                    {columnas.map((c) => (
                      <Celda key={c.variable} variable={c.variable} valor={e.latest[c.variable]} />
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </section>

      <section className="bloque">
        <h3>Cómo leer estos datos</h3>
        <div className="como-leer">
          {COMO_LEER.map(([titulo, texto]) => (
            <article key={titulo} className="tarjeta">
              <h4>{titulo}</h4>
              <p>{texto}</p>
            </article>
          ))}
        </div>
      </section>
    </>
  )
}
