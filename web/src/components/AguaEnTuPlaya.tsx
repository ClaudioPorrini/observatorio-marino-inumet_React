import { useState } from 'react'
import { PUNTO_INICIAL, UMBRAL_ANOMALIA } from '../config'
import { formatoDia, formatoValor } from '../format'
import type { PuntosJson } from '../types'

// Mismos colores que la escala de anomalía (azul = más fría, naranja = más cálida).
const TRAMOS = ['#2c6fb3', '#4f8fc6', '#7fb2d9', '#b5d4e8', '#eef2f3', '#f5cdb0', '#f0a878', '#e5804a', '#d2601f']
const ANCHO = 300
const RANGO = 3 // la barra va de −3 a +3 °C

/** Último valor no nulo de una serie y su índice (los últimos días pueden venir vacíos). */
function ultimo(valores: (number | null)[]): { i: number; v: number } | null {
  for (let i = valores.length - 1; i >= 0; i--) {
    const v = valores[i]
    if (typeof v === 'number') return { i, v }
  }
  return null
}

/** "El agua en tu playa": el dato satelital leído para un lugar, en una frase. */
export default function AguaEnTuPlaya({ datos }: { datos: PuntosJson }) {
  const [id, setId] = useState<string>(
    () => datos.puntos.find((p) => p.id === PUNTO_INICIAL)?.id ?? datos.puntos[0]?.id ?? '',
  )
  const punto = datos.puntos.find((p) => p.id === id) ?? datos.puntos[0]
  if (!punto) return null

  const sst = ultimo(punto.sst)
  // La anomalía se toma del mismo día que la temperatura (no de otro día, aunque sea más nuevo).
  const a = sst ? punto.anom[sst.i] : null
  const anom = typeof a === 'number' ? a : null

  let frase = 'Sin dato reciente para este lugar'
  let detalle = ''
  if (sst && anom !== null) {
    if (anom > UMBRAL_ANOMALIA) frase = 'El agua está más cálida de lo normal'
    else if (anom < -UMBRAL_ANOMALIA) frase = 'El agua está más fría de lo normal'
    else frase = 'El agua está normal para la fecha'
    detalle = `${formatoValor(Math.abs(anom), 1)} °C por ${anom >= 0 ? 'encima' : 'debajo'} de lo habitual para esta fecha.`
  } else if (sst) {
    frase = 'Temperatura del agua'
  }
  const marca = anom === null ? null : Math.max(4, Math.min(ANCHO - 4, ((anom + RANGO) / (2 * RANGO)) * ANCHO))
  const paso = ANCHO / TRAMOS.length

  return (
    <section className="playa" aria-labelledby="playa-titulo">
      <div className="playa-texto">
        <h2 id="playa-titulo">El agua en tu playa, en una frase</h2>
        <p className="nota">El mismo dato del mapa, leído para un lugar: cuánto marca y si es normal para la época.</p>
        <div className="pildoras" role="group" aria-label="Lugar de la costa">
          {datos.puntos.map((p) => (
            <button key={p.id} type="button" className="pildora" aria-pressed={p.id === punto.id} onClick={() => setId(p.id)}>
              {p.nombre}
            </button>
          ))}
        </div>
      </div>

      <div className="tarjeta-oscura" aria-live="polite">
        <div className="oscura-sobre">Temperatura del agua · {punto.nombre}</div>
        <div className="oscura-cifra">
          {sst ? formatoValor(sst.v, 1) : '—'}
          <span className="oscura-unidad"> °C</span>
        </div>
        <div className="oscura-frase">{frase}</div>
        {detalle && <div className="oscura-detalle">{detalle}</div>}
        {marca !== null && (
          <>
            <svg className="barra-anomalia" viewBox={`0 0 ${ANCHO} 28`} preserveAspectRatio="none" aria-hidden="true">
              {TRAMOS.map((c, i) => (
                <rect key={c} x={i * paso} y={8} width={paso + 0.5} height={12} fill={c} />
              ))}
              <rect x={marca - 4} y={1} width={8} height={26} rx={3} fill="#193b42" />
              <rect x={marca - 2} y={3} width={4} height={22} rx={2} fill="#ffffff" />
            </svg>
            <div className="barra-extremos">
              <span>Más fría</span>
              <span>Normal para la fecha</span>
              <span>Más cálida</span>
            </div>
          </>
        )}
        <div className="oscura-pie">
          {sst ? `Dato satelital del ${formatoDia(datos.fechas[sst.i] ?? '')}` : 'Sin dato en el período'} · {datos.fuente}
        </div>
      </div>
    </section>
  )
}
