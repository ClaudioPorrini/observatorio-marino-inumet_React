import { PRONOSTICO_URL } from '../config'

// Logo opcional: si existe src/assets/inumet-logo.(jpg|png|svg) se incluye en el build;
// si no existe, el header se ve igual (sin logo) y nada falla.
const logos = import.meta.glob<string>('../assets/inumet-logo.*', { eager: true, import: 'default' })
const logoSrc = Object.values(logos)[0]

/** Banda superior: identidad + las dos pestañas del área marina (Pronóstico | Observatorio).
 *  "Pronóstico" es un enlace (config.PRONOSTICO_URL); el Observatorio es esta web. */
export default function Header() {
  return (
    <header className="cabecera">
      <div className="cabecera-in">
        <div className="marca">
          {logoSrc && <img src={logoSrc} alt="INUMET" />}
          <h1>
            Observatorio Marino
            <br />y Costero
          </h1>
        </div>
        {PRONOSTICO_URL && (
          <nav className="marino" aria-label="Área marina">
            <a href={PRONOSTICO_URL}>Pronóstico</a>
            <span aria-current="page">Observatorio</span>
          </nav>
        )}
      </div>
    </header>
  )
}
