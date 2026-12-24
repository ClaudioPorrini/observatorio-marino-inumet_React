// Textos en palabras simples de cada producto satelital (diseño v2).
// Única fuente: los usa la lista de productos y el recuadro "Cómo leerlo".

export type ProductoId = 'sst' | 'anom' | 'modis' | 'viirs' | 'frente' | 'frente_goes'

export interface TextoProducto {
  nombre: string // cómo lo diría cualquier persona
  tecnico: string // nombre técnico y fuente, en chico
  como: string // cómo leer la imagen
  ojo: string // qué tener en cuenta
  fuente: string
  experimental?: boolean
  frio?: string // extremos de la leyenda, en palabras
  calido?: string
}

export const TEXTOS: Record<ProductoId, TextoProducto> = {
  sst: {
    nombre: 'Temperatura del mar',
    tecnico: 'TSM · MUR-GHRSST · 1 km',
    como: 'Azul es agua fría y rojo es agua cálida. Hacé clic en el mar para leer el valor en ese punto.',
    ojo: 'Es la superficie vista desde el satélite: en la orilla puede diferir de lo que sentís.',
    fuente: 'MUR-GHRSST, NASA',
    frio: 'Más fría',
    calido: 'Más cálida',
  },
  anom: {
    nombre: '¿Más cálida o más fría de lo normal?',
    tecnico: 'Anomalía de TSM · MUR',
    como: 'Azul: más fría que lo habitual para la fecha. Rojo: más cálida. Hacé clic en el mar para leer el valor.',
    ojo: 'Lo habitual es el promedio 2003–2014 para ese mismo día del año.',
    fuente: 'MUR-GHRSST, NASA',
    frio: 'Más fría de lo normal',
    calido: 'Más cálida de lo normal',
  },
  viirs: {
    nombre: 'La costa desde el espacio',
    tecnico: 'Color real · VIIRS',
    como: 'Es una foto: el marrón es agua del Río de la Plata con sedimento y el azul es agua oceánica.',
    ojo: 'Con nubes no se ve el mar.',
    fuente: 'NASA GIBS',
  },
  modis: {
    nombre: 'La costa desde el espacio (MODIS)',
    tecnico: 'Color real · MODIS Aqua',
    como: 'Es una foto: el marrón es agua del Río de la Plata con sedimento y el azul es agua oceánica.',
    ojo: 'Con nubes no se ve el mar.',
    fuente: 'NASA GIBS',
  },
  frente: {
    nombre: 'Frente de turbidez, una vez por día',
    tecnico: 'MODIS · diario',
    como: 'La línea marca dónde se encuentra el agua del Río de la Plata con la del océano.',
    ojo: 'Producto en prueba. Solo se detecta en días despejados.',
    fuente: 'MODIS, NASA',
    experimental: true,
  },
  frente_goes: {
    nombre: 'Frente de turbidez, cada hora',
    tecnico: 'GOES · una imagen por hora',
    como: 'El mismo frente con el satélite GOES. “Últimas 24 h” muestra la película del día.',
    ojo: 'Producto en prueba, en calibración contra el frente diario. Solo de día.',
    fuente: 'NOAA GOES-East',
    experimental: true,
  },
}
