# CORPUS-13 — Backends PDF alternativos y fallback

**Estado:** implementado en el checkout; pendiente de revisión y publicación. **Fuente:** `CORPUS_PIPELINE_SPEC.md` §6.2 y lote 13. El checkout y las decisiones explícitas del mantenedor prevalecen sobre la propuesta.

## Objetivo y estado comprobado

Añadir candidatos textuales de `pypdfium2` y `pdfminer.six` y seleccionar uno con evidencia por página cuando el backend inicial `pypdf` falle o deje dudas. CORPUS-12 ya implementa `PdfExtractor`/`preflight_pdf`, cobertura por página, límites de `pypdf`, revisiones parciales y gate de permisos en el pipeline. No hay interfaz de candidatos, backends alternativos, comparación ni fallback. `pyproject.toml` y `uv.lock` solo declaran `pypdf` para PDF. Un número alto de caracteres no demuestra calidad.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/extractors/pdf_backends.py` | Puerto interno de candidato/resultado y adaptadores perezosos `pypdf`, `pypdfium2`, `pdfminer.six`; texto preexistente únicamente. |
| Crear | `mason/data/extractors/pdf_selection.py` | Comparación determinista por página, presupuesto de intentos, selección, abstención y reporte de divergencia. |
| Actualizar | `mason/data/extractors/pdf.py` | Orquestar candidatos sin duplicar extractor o pipeline público; conservar preflight y contratos de CORPUS-12. |
| Actualizar tras evaluación | `pyproject.toml`, `uv.lock`, `mason/data/config.py` | Compatibilidad Python 3.13, licencia, dependencia directa/opcional, orden y límites de backends opt-in. |
| Actualizar | `mason/data/pipelines/txt.py`, `docs/data/pdf.md`, `AGENTS.md` | Integrar configuración y diagnósticos en el runner existente, sin cambiar permisos o manifiestos históricos. |
| Crear | `tests/data/test_pdf_fallback.py`, `docs/data/pdf-fallback.md` | Falsos deterministas, fixtures sintéticos, trazabilidad y límites observables. |

## Contrato propuesto

- **Candidato y selección:** un candidato tipado identifica backend/versión, página, modo, texto, estado, métricas y diagnóstico. El bloque elegido conserva su backend concreto en `Provenance`; la revisión incluye configuración, versiones y política de selección. No unir fragmentos de distintos motores sin evidencia de alineación.
- **Activación:** `pypdf` sigue primero. Ejecutar otro motor solo ante fallo, vacío material, CID/U+FFFD u otra señal declarada; la comparación muestral opt-in para evaluación queda separada del camino normal. Si el primero es aceptable, no cargar ni ejecutar los alternativos.
- **Calidad provisional:** comparar cobertura estructural, caracteres de reemplazo, controles, PUA, patrones CID con contexto, similitud entre textos y coherencia de orden. Las métricas son señales; nunca escoger por longitud máxima. Diferencias materiales sin evidencia suficiente producen abstención/partialidad, no una respuesta inventada.
- **Límites y permisos:** cuotas por intento/página/documento, salida, streams y tiempo; cargar dependencias solo en la ruta usada. No renderizar imágenes, hacer OCR, invocar red ni eludir cifrado. Mantener autorización de fuente, finalidad y split existentes. Definir una frontera de tiempo/aislamiento si el backend no puede garantizar límites en proceso.
- **Compatibilidad:** no cambiar el texto/revisión de un PDF CORPUS-12 aceptado cuando el fallback esté deshabilitado. Versionar esquema de reporte e identidad de política al activar otros motores; conservar `DocumentIR` 1.1, vistas y verificadores actuales.

## Pasos ordenados

1. **13.1 — Evaluar dependencias y API.** Verificar versiones reales, licencia y Python 3.13 de `pypdfium2`/`pdfminer.six`; medir con fixtures si exponen capa textual sin renderizado y qué límites pueden imponerse. Resolver política de extras antes de cambiar `pyproject.toml`/`uv.lock`.
2. **13.2 — Fijar candidato y reporte.** Definir objeto interno inmutable de intento/candidato, métricas y denominadores; registrar backend, versión, modo, páginas, duración, fallo y elección sin texto sensible. Contrastar con cobertura CORPUS-12 y diagnósticos del lote 14 sin acoplamiento circular.
3. **13.3 — Adaptadores y presupuestos.** Añadir primero falsos deterministas y luego motores reales con carga perezosa, cuotas y limpieza de recursos. Un fallo de un backend no destruye otro candidato válido ni se clasifica como éxito silencioso.
4. **13.4 — Selector conservador.** Ejecutar fallback solo con disparador explícito; comparar por página y abstenerse en divergencia no resuelta. Preservar páginas parciales y la prohibición de entrenamiento de revisiones parciales.
5. **13.5 — Integración y regresión.** Conectar dentro de `PdfExtractor`/runner actual, documentar cambios de configuración/revisión y actualizar `AGENTS.md` solo cuando exista código.

## Pruebas y aceptación

- Un `pypdf` simulado falla en una página y un backend alternativo real recupera allí texto de capa existente. Sin disparador no se importa ni ejecuta backend alternativo; con todos los candidatos fallidos se registra abstención y no se exporta texto.
- Dos salidas sustancialmente distintas no se mezclan ni se resuelven por longitud. El reporte identifica motor, versión, modo, páginas, métricas, duración, fallo y candidato seleccionado. Los bloques elegidos remiten al candidato exacto.
- Probar cuotas, dependencia opcional ausente, texto sobre imagen, PDF cifrado, mixto, CID literal frente a señal provisional, salida inestable y ausencia de OCR/renderizado/red. Usar solo fixtures sintéticos y proveedores falsos.
- Ejecutar suite de datos Python 3.13, import ligero, `verify_run`, lock offline y `git diff --check`. Medir tiempo/memoria antes de anunciar límites; no afirmar superioridad de un backend sin benchmark.

## Riesgos y decisiones abiertas

El contrato público de activación/orden de backends, dependencias obligatorias frente a extras y umbrales de similitud necesita decisión antes de fijarse. El PDF básico carece de timeout duro de CPU; si un backend no ofrece cancelación verificable, limitar su uso o aislar el intento antes de aceptar archivos hostiles. CID/CMap y recuperación de fuentes son lotes 14–15; este lote solo usa señales conservadoras y no reescribe Unicode por intuición.
