# CORPUS-17 — Reconstrucción geométrica PDF

**Estado:** implementado en el checkout; pendiente de revisión y publicación. **Base:** `feat/corpus-pipeline` en `602735f`, con CORPUS-15/16 publicados. **Fuentes:** `CORPUS_PIPELINE_SPEC.md` §6.4 y lote 17; `docs/data/pdf.md`, `pdf-fallback.md`, `pdf-recovery.md` y `pdf-repair.md`.

## Objetivo y contrato actual

Reconstruir un orden de lectura defendible para páginas digitales con columnas y rotación, conservando posiciones y dudas. Hoy `PdfExtractor` usa `pypdf` en modo `plain` y crea un `pdf_page` con texto por página; guarda el ángulo de rotación, pero no cajas ni líneas. El fallback puede elegir texto de `pypdfium2` o `pdfminer.six`, y la recuperación CID puede sustituir el texto seleccionado. `Provenance` ya admite `bbox` y `bbox_space`; `Block` permite un padre sin texto con hijos. La normalización actual protege `pdf_page` como bloque genérico.

## Impacto arquitectónico y operaciones previstas

| Operación | Lugar | Contrato |
|---|---|---|
| Crear | `mason/data/extractors/pdf_layout.py` | Evidencia interna acotada de glifos/líneas y cajas, transformación de coordenadas, agrupación y decisión `ordered`/`abstained` con razones tipadas. Sin OCR ni renderizado. |
| Actualizar | `mason/data/extractors/pdf.py`, `pdf_backends.py` solo si hace falta | Capturar geometría del motor elegido, cotejarla con el texto exacto seleccionado y producir bloques ordenados solo cuando la correspondencia sea comprobable. Mantener el texto heredado si se abstiene. |
| Actualizar | `mason/data/config.py`, `mason/data/pipelines/txt.py` | Opción `pdf.layout` opt-in, cuotas y versión de política en el digest efectivo solo al activarla. |
| Revisar | `mason/data/document.py`, `mason/data/exporters/document.py`, `mason/data/normalization/`, `mason/data/reports/` | Reutilizar `bbox`/`bbox_space` y el árbol existente; validar que snapshots, vistas y `verify_run` acepten el nuevo linaje sin duplicar texto. Cambiar contratos compartidos solo si una prueba demuestra la necesidad. |
| Crear/actualizar | `tests/data/test_pdf_layout.py`, pruebas PDF/pipeline, `docs/data/pdf-layout.md`, `AGENTS.md` | Fixtures sintéticos, compatibilidad, seguridad y límites documentados. |

## Contrato propuesto

1. La opción queda desactivada por defecto. Sin activarla, texto, bloques, revisión, cobertura y reportes de CORPUS-12 a 16 permanecen idénticos. No se cambia el modelo de permisos ni la política de parcialidad.
2. Evaluar primero la API geométrica de `pypdf` ya fijada en el lock y la geometría de `pdfminer.six` ya opcional. Elegir el menor adaptador que supere fixtures; `pdfplumber` requiere evidencia de mejora y decisión de dependencia antes de incorporarlo. No atribuir geometría de un motor al texto de otro. El texto recuperado por CORPUS-15 se ordena solo si sus ocurrencias se alinean de modo exacto; de lo contrario, abstención.
3. Definir un espacio de coordenadas versionado, con origen, unidades y rotación explícitos. Rechazar cajas no finitas, matrices singulares, páginas fuera de cuota, texto sin correspondencia o geometría incompleta. Preservar página, fuente, revisión, localizador, motor y caja por bloque; los fragmentos internos no deben convertirse en una segunda fuente de texto.
4. El ordenamiento trata regiones y columnas con reglas deterministas y umbrales dimensionados por tamaño de fuente/página. Respetar la secuencia de tags solo tras verificar cobertura y correspondencia; la presencia de tags no basta. No invertir caracteres RTL ni texto vertical por regla global: conservar su secuencia Unicode y abstenerse si la dirección no queda sustentada.
5. Ante evidencia suficiente, un `pdf_page` padre sin texto contiene hijos de línea o región con IDs estables y `Provenance.bbox`. El renderizador de vistas recorre cada hoja una vez. Ante incertidumbre material, conservar el bloque de página y texto seleccionados, registrar diagnóstico `PDF_LAYOUT_ABSTAINED` y una métrica de líneas/regiones no resueltas; no presentar un orden inferido como garantizado. Versionar el diagnóstico y el resumen en `PDF_COVERAGE` únicamente con la opción activa.

## Pasos ordenados

1. Congelar fixtures de una y dos columnas, rotación, `CropBox`, texto mixto horizontal/vertical/RTL, fuente incompleta y secuencia de tags válida/engañosa. Medir qué motor entrega texto y geometría cotejables; registrar decisión y licencia/dependencia si cambia el lock.
2. Implementar captura geométrica con límites de eventos, matrices, profundidad, caracteres, tiempo y memoria acordes con el extractor actual. Normalizar coordenadas y probar transformaciones con cajas esperadas.
3. Añadir alineación exacta con la salida seleccionada y algoritmo de regiones/columnas. Emitir abstención explícita en fallback, recuperación o tags no alineables.
4. Integrar opción, bloques/procedencia, reportes y verificación de run sin alterar revisiones heredadas; comprobar que no se duplica texto en TXT/Markdown.
5. Documentar familias soportadas, métricas observables, límites y resultado de pruebas con Python 3.13.

## Pruebas y aceptación

- Dos columnas sintéticas mantienen el orden esperado; página rotada y `CropBox` conservan cajas coherentes; mezcla de orientaciones se ordena solo con evidencia.
- Un PDF sin geometría confiable, uno con tags engañosos y un fallback cuyo texto no alinea conservan el texto previo y declaran abstención. RTL y vertical no sufren inversión arbitraria.
- `DocumentIR` roundtrip, IDs/digests estables, vistas TXT/Markdown, permisos, parcialidad y `verify_run` siguen válidos. La opción apagada conserva fixtures de regresión de CORPUS-12 a 16.
- Suite `tests/data` con Python 3.13, `uv lock --check --offline` si cambia configuración/dependencia, y `git diff --check`. Sin red, OCR, descargas ni modelos.

## Riesgos y decisiones abiertas

- La fuente de geometría inicial y el umbral de alineación requieren prueba con los motores reales; no se fija `pdfplumber` por anticipado.
- Una página puede tener geometría válida y orden semántico ambiguo. Sin corpus humano etiquetado, las métricas son evidencia de cobertura/abstención, no precisión global.
- Los bytes reparados por CORPUS-16 no se retienen: el layout debe operar en la misma extracción temporal, sin prometer reconstrucción posterior desde el hash.
- CORPUS-18 dependerá del contrato de líneas/cajas/versiones decidido aquí. CORPUS-19 tratará tablas, notas y ecuaciones; no clasificarlas como prosa en este lote.
