# CORPUS-10 — DOCX

**Estado:** implementado en el worktree `feat/corpus-pipeline`; sin commit ni push al guardar este plan.

**Fuente:** `CORPUS_PIPELINE_SPEC.md`, lote 10 y §7.1. El checkout y las decisiones explícitas del mantenedor prevalecen sobre la propuesta.

**Dependencia:** CORPUS-03 (preflight ZIP/XML), CORPUS-07 (vistas) y la frontera ZIP/XML de CORPUS-09. Reutiliza `DocumentIR` 1.1, `SourceRecord`, `SnapshotStore`, calidad, permisos y manifiestos 1.1.

## Contrato y alcance

- `.docx` requiere firma ZIP, preflight y `extraction.formats` con `docx` explícito. Se localiza el documento principal mediante la relación `officeDocument`; no se elige un XML por nombre supuesto.
- `DocxExtractor` recorre `w:body` en orden real: párrafo, tabla y párrafo conservan su posición. Representa filas/celdas en IR; detecta `Heading1`–`Heading6` y agrupa párrafos con numeración explícita `numPr`, consultando `numbering.xml` para distinguir viñetas y numeración.
- La vista final omite `w:del` y `w:moveFrom`, e incluye inserciones vigentes. Las notas al pie y al final referenciadas se emiten una vez en orden de referencia, después del cuerpo. Encabezados y pies se omiten por defecto; `DocxExtractor(include_headers=True)` los incorpora para revisión.
- Macros y ActiveX nunca se ejecutan. Una parte `vbaProject.bin` se diagnostica sin interpretarla; el preflight ZIP puede leer sus bytes para validar el contenedor. Dibujos, objetos y tablas anidadas no reconstruidos reciben `DOCX_UNSUPPORTED_ELEMENT`; una nota ausente recibe `DOCX_NOTE_MISSING`.
- IDs, localizadores, procedencia, digest de hojas y revisión conservan la identidad del DOCX original. Vistas TXT/Markdown y exportación de entrenamiento reutilizan el gate existente de permiso, calidad y split.

## Ejecución y archivos

1. [x] Reutilizar `mason/data/extractors/archive.py` para ZIP/XML local acotado.
2. [x] Añadir `mason/data/extractors/docx.py` con párrafos, tablas, estilos, numeración explícita, vista final y notas.
3. [x] Integrar `.docx` en configuración, inventario, pipeline y manifiestos existentes, sin dependencias nuevas ni segundo runner.
4. [x] Añadir fixtures sintéticos y documentación en `tests/data/test_structured_archives.py` y `docs/data/epub-docx.md`.

## Verificación y límites

La suite de datos de Python 3.13 pasó **87 pruebas**; el archivo estructurado pasó **7 pruebas**, incluyendo párrafo-tabla-párrafo, eliminaciones e inserciones, lista numerada, notas, macro inerte, cuotas, rutas inseguras e integración con `verify_run`. `uv lock --check --offline` y `git diff --check` pasaron. La suite global se interrumpió tras más de diez minutos dentro de un `COMMIT` SQLite de `tests/constitution/test_judges.py`; no se obtuvo resultado global.

**Pendiente:** ecuaciones semánticas, cambios complejos de sección, comentarios, listas heredadas solo del estilo, tablas anidadas y representación gráfica. El extractor conserva lo verificable y diagnostica parte de lo omitido; no afirma fidelidad integral de OOXML ni concede permiso de uso o autoridad normativa.
