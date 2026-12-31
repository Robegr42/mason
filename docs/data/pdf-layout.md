# CORPUS-17: orden geométrico PDF opt-in

## Activación y compatibilidad

`extraction.pdf.layout: true` requiere incluir `pdf` en `extraction.formats`. Está apagado por defecto: CORPUS-12 a 16 conservan texto, bloques, revisiones y reportes. La opción y la política `pdf-layout-1` entran en el digest de configuración. La cobertura activada usa esquema 1.4.

El extractor vuelve a visitar la capa textual con `pypdf` y exige coincidencia exacta entre la concatenación de eventos y su texto `plain`, y entre ese texto (tras `strip`) y el candidato elegido. Si ganó un fallback o una recuperación CID sin geometría propia alineada, se abstiene; nunca atribuye coordenadas de `pypdf` a otro motor.

## Salida y límites

Una página ordenada es un padre `pdf_page` sin texto con hijos `pdf_line`, IDs/localizadores estables, columna e índices de eventos. Cada línea conserva `Provenance.bbox` en el espacio `pdf-display-estimate-1`: el origen sale de la matriz PDF y el ancho se **estima** desde tamaño de fuente, no representa una caja exacta de glifo. Las vistas recorren cada hoja una sola vez.

La ruta normaliza `CropBox` y rotaciones de 0/90/180/270 grados. Agrupa dos columnas solo con separación horizontal, al menos dos líneas por grupo y solapamiento vertical. Hasta 2.000 eventos y `max_output_chars` limitan trabajo. Matrices no finitas, escritura vertical/RTL no sustentada, cajas fuera de página, solapamientos ambiguos, brechas horizontales inciertas y texto no alineado conservan el bloque anterior y emiten `PDF_LAYOUT` con razón. `PDF_COVERAGE.layout` registra conteos y estados sin texto. Los tags PDF no se usan como autoridad de orden en esta versión: no se ha verificado su cobertura ni consistencia.

`tests/data/test_pdf_layout.py` cubre columnas, rotación, procedencia, vistas, digest, fallback y abstención. No hay OCR, renderizado, red, modelos, dependencia nueva ni garantía de orden semántico universal. Tablas, notas y ecuaciones siguen pendientes de CORPUS-19.
