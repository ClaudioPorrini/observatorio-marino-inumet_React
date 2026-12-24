interface Props {
  /** Dirección meteorológica en grados: de dónde VIENE el viento. */
  desde: number
  tam?: number
  className?: string
}

/** Flecha de viento: apunta hacia donde VA el viento (desde + 180°).
 *  El giro va en el atributo transform del SVG (no es estilo en línea: compatible con la CSP). */
export default function Flecha({ desde, tam = 28, className }: Props) {
  const giro = (((desde + 180) % 360) + 360) % 360
  return (
    <svg className={className ? `flecha ${className}` : 'flecha'} width={tam} height={tam} viewBox="0 0 24 24" aria-hidden="true">
      <g transform={`rotate(${giro} 12 12)`}>
        <path d="M12 21V3M5 10l7-7 7 7" />
      </g>
    </svg>
  )
}
