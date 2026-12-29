# CORPUS-13: fallback textual PDF local

El extractor PDF conserva `pypdf` y la política de cobertura
`pdf-basic-coverage-1.1` por defecto. Los motores alternativos son opt-in:

```yaml
data_curation:
  extraction:
    formats: [pdf]
    pdf:
      fallback_backends: [pypdfium2, pdfminer.six]
      compare_pages: false
      max_fallback_pages: 25
```

Instalar el extra `mason-ai[pdf-fallback]` para usar ambos motores. Si falta
uno, su intento se registra como `missing` y el otro puede continuar.
`compare_pages: true` compara incluso páginas que `pypdf` considera
limpias; exige al menos un motor alternativo.

## Contrato implementado

- Primero `pypdf` valida firma, estructura, cifrado, límite de páginas y
  evidencia de cobertura. Los alternativos leen solo capas textuales
  existentes. No hay OCR, renderizado, red ni reparación CID.
- El fallback se dispara en página vacía, fallo de `pypdf`, texto con U+FFFD,
  controles, caracteres PUA o patrón literal `(cid:n)`. El modo de comparación
  ejecuta el selector en todas las páginas.
- Cada motor alternativo corre en un proceso hijo con límite de CPU (6 s),
  memoria virtual (1 GiB), salida de archivo nula y espera máxima del padre
  (8 s) por intento. La salida textual se acota por `max_output_chars` y
  1 millón de caracteres por página.
  Solo se intentan 25 páginas por documento por defecto; agotada la cuota,
  las páginas que requieren fallback quedan inciertas.
- El selector admite un candidato limpio si no hay otra salida limpia
  contradictoria. Si dos salidas limpias difieren tras normalizar espacios,
  se abstiene y marca la página incierta. No fusiona fragmentos ni elige por
  longitud. Los patrones CID solo activan una señal.
- `PDF_COVERAGE` pasa a esquema 1.1 al activar fallback, con intentos,
  señales, versión, estado y elección por página, sin texto en el reporte.
  El bloque elegido registra motor, versión y página en procedencia.
  La revisión incluye configuración, versiones instaladas y política
  `pdf-fallback-1`; sin fallback conserva digest y esquema anteriores.
- Una página material sin texto mantiene estado parcial y gate de
  entrenamiento del pipeline. El fallback no cambia permisos ni splits.

## Integración con diagnóstico de caracteres (CORPUS-14)

`character_diagnostics: true` puede combinarse con `fallback_backends`. El
diagnóstico inspecciona el PDF original por página y registra el motor/versión
del candidato elegido en `PDF_CHARACTER_DIAGNOSTICS.pages[].candidate`; no
sustituye ni modifica `fallback.attempted_pages`. Si el candidato elegido aún
presenta una pérdida material de mapa o una señal de artefacto no explicada,
la página se abstiene con `PDF_CHARACTER_MAPPING_UNCERTAIN` y sigue el gate de
parcialidad existente. La activación del diagnóstico no cambia los
disparadores ni la selección de CORPUS-13 y, con ambos activos,
`PDF_COVERAGE` usa esquema `1.2`. Detalles en
[pdf-characters.md](pdf-characters.md).

## Integración con recuperación determinista (CORPUS-15)

Con `character_recovery: true` (que exige `character_diagnostics: true`), el
resolver de CORPUS-15 se ejecuta después de la selección de fallback solo
ante pérdida material o candidato vacío con operadores de texto. El bloque
recuperado conserva el motor/versión originales del candidato seleccionado y
añade `recovery.source_engine`/`source_engine_version`; `PDF_COVERAGE` 1.3
mantiene `fallback.attempted_pages` y añade el resumen `recovery`. Si existe
cualquier candidato limpio competidor divergente del texto reconstruido, la
página se abstiene (`competing_candidate_divergence` o
`candidate_divergence_unexplained`) en vez de mezclar motores. Ver
[pdf-recovery.md](pdf-recovery.md).

Si CORPUS-16 repara estructuralmente el PDF, `pypdf` y los motores de fallback
reciben la copia reparada exacta y la procedencia del bloque conserva el
linaje `source_repair`; ver [pdf-repair.md](pdf-repair.md).

## Límites y decisiones

La comparación es léxica y conservadora. Diferencias de orden, contenido o
Unicode no se resuelven semánticamente. No hay umbrales calibrados porque
todavía no existe corpus PDF humano etiquetado; sigue el gate binario.
El tiempo real no se guarda en el snapshot para mantenerlo reproducible;
`timeout` sí queda como estado de intento.

`pypdfium2` 5.16.1 (BSD-3-Clause/Apache-2.0) y `pdfminer.six` 20260107
(MIT) admiten Python 3.13. En el fixture sintético local,
`pdfminer.six` recupera texto y PDFium puede agotar los 8 s al abrir una
página; ese caso se registra como timeout y no bloquea el siguiente motor.
No se infiere superioridad general de ninguno.

Metadatos de distribución: [pypdfium2 en PyPI](https://pypi.org/project/pypdfium2/5.16.1/)
y [pdfminer.six en PyPI](https://pypi.org/project/pdfminer.six/20260107/).
