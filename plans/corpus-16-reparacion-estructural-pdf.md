# CORPUS-16 — Reparación estructural PDF opt-in

**Estado:** implementado en el checkout; pendiente de revisión y publicación. **Base:** `feat/corpus-pipeline` en `0cfbe5a`, `CORPUS_PIPELINE_SPEC.md` §6.2 y lote 16. Este plan no autoriza descifrado, OCR ni reparación semántica de Unicode.

## Objetivo y estado comprobado

Permitir un reintento acotado de PDFs estructuralmente dañados sobre una copia local temporal, sin alterar el original ni convertir un error de seguridad en admisión. Hoy `preflight_pdf` usa `pypdf` estricto y `mason/data/ingestion/scanner.py::_pdf` rechaza el archivo antes de que `mason/data/pipelines/txt.py::_process_entry` cree `Source`. El `Source` valida bytes contra `SourceRecord.source_sha256` original; `PdfExtractor` también exige firma y preflight propios. No existe estado de inventario reparable, adaptador qpdf/pikepdf, recibo de reparación ni opción `pdf.repair`. `verify_run` comprueba snapshots/manifiestos del flujo vigente.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta orientativa | Contrato |
|---|---|---|
| Crear | `mason/data/extractors/pdf_repair.py` | Puerto interno de intento/recibo y adaptadores opcionales qpdf/pikepdf, con entrada/salida acotadas, timeout, limpieza y hashes; jamás sobrescribir origen. |
| Actualizar | `mason/data/ingestion/scanner.py` | Clasificar como `repair_pending` solo fallos estructurales elegibles si la opción está activa, conservando hash/tamaño y diagnóstico original. Nunca ejecutar reparación antes de validar fuente/finalidad. |
| Actualizar | `mason/data/pipelines/txt.py` y `mason/data/ingestion` dispatch | Tras validar `SourceRecord`, hash, formato y permisos aplicables, ejecutar un único reintento controlado y pasar bytes reparados al extractor existente mediante una interfaz que conserve el `Source` original. No fabricar otro `SourceRecord`. |
| Actualizar | `mason/data/extractors/pdf.py` | Revalidar firma, cifrado, páginas y límites del resultado; guardar recibo y digest de bytes reparados en revisión/procedencia. Fallback CORPUS-13 y diagnóstico/recuperación 14–15 operan sobre el candidato reparado solo con linaje explícito. |
| Evaluar/actualizar | `pyproject.toml`, `uv.lock`, `mason/data/config.py` | Extra opcional y política de activación. Verificar APIs, licencias, Python 3.13, versión de qpdf y disponibilidad real; no añadir ambos motores por inercia. |
| Crear/actualizar | `tests/data/test_pdf_repair.py`, `docs/data/pdf-repair.md`, `docs/data/pdf.md`, `AGENTS.md` | Fixtures sintéticos, trazabilidad, límites, estados y alcance publicado. |

## Contrato propuesto

- **Elegibilidad estricta:** solo `DOCUMENT_CORRUPTED` estructural procedente del preflight de un archivo con firma PDF y cuotas de inventario satisfechas. `DOCUMENT_ENCRYPTED`, `RESOURCE_LIMIT`, `DOCUMENT_TOO_LARGE`, `FORMAT_MISMATCH`, symlink, cambio de archivo, fuente rechazada y falta de permisos nunca se reparan ni se reclasifican automáticamente.
- **Identidad:** la entrada sigue siendo el archivo original y su SHA-256; el reparador trabaja con una copia privada temporal, produce un SHA-256 distinto para su salida y un recibo con herramienta/versión/configuración, diagnóstico inicial, intento, límites, estado, tamaño, hash, preflight posterior y decisión. El recibo no incluye bytes PDF ni texto. La revisión derivada ata original, salida y política de reparación; la existencia de una copia reparada no otorga permiso de entrenamiento.
- **Revalidación:** exigir firma, ausencia de cifrado, límites de bytes/streams/páginas, `preflight_pdf` estricto y extracción normal sobre la salida. Si hay texto parcial, conserva el gate binario; si la reparación cambia/oculta páginas o no conserva una relación verificable con el original, abstenerse. No se infiere corrección de Unicode, CMap o layout.
- **Aislamiento:** un intento por motor y documento, orden explícito, presupuesto total de tiempo/bytes/CPU/memoria y cierre forzado por timeout. No ejecutar comandos arbitrarios construidos con rutas del documento; usar `argv` fijo, descriptores/archivos temporales privados y limpieza incluso tras fallo. `pikepdf` requiere límites equivalentes antes de activarse para entradas hostiles.
- **Compatibilidad:** sin `pdf.repair` activado, estados de inventario, mensajes, revisiones, snapshots y `verify_run` mantienen el comportamiento de CORPUS-12 a 15. Con reparación, versionar estado/recibo/política y preservar verificadores existentes, ampliándolos para comprobar el linaje sin afirmar reproducción byte a byte si la salida temporal no se retiene.

## Pasos ordenados

1. **16.1 — Evaluar herramientas y frontera.** Probar qpdf CLI y pikepdf con fixtures de daño reparable/irrecuperable; confirmar opciones concretas, comportamiento con cifrado, Python 3.13, licencias y límites reales. Elegir adaptador inicial y extra; registrar por qué se difiere el otro si corresponde.
2. **16.2 — Fijar estado y recibo.** Añadir `repair_pending` tipado al inventario, sin llamar reparación allí. Definir errores elegibles, esquema del recibo, digest de configuración y política de retención de copia reparada. Resolver cómo `verify_run` comprueba el recibo y qué garantía de reproducibilidad ofrece sin conservar bytes.
3. **16.3 — Implementar intento aislado.** Crear copia temporal privada del original verificado, aplicar cuotas y timeout, capturar solo códigos/contadores seguros y destruir temporales. Un fallo de motor queda registrado; no encadenar reparaciones indefinidamente ni tolerar salida vacía/excesiva.
4. **16.4 — Reingresar al pipeline.** Validar de nuevo el resultado con `preflight_pdf`; mantener `SourceRecord` y hash originales mientras `PdfExtractor` recibe explícitamente bytes derivados y recibo. Vincular bloques y revisión al resultado exacto. Ejecutar fallback/diagnóstico de caracteres sobre bytes realmente usados, sin perder la identidad original.
5. **16.5 — Cerrar compatibilidad.** Documentar perfiles, errores, temporales y límites. Actualizar tests de inventario, pipeline, snapshots, `verify_run`, permisos, split y exportación; revisar import ligero y lock.

## Pruebas y aceptación

- PDF sintético con estructura reparable supera reintento opt-in, preflight estricto posterior y extracción normal; el original/hash no cambian. El mismo archivo, con opción desactivada, conserva rechazo histórico. El recibo enlaza herramienta, versión, hashes, diagnósticos y revisión sin texto privado.
- Casos negativos: cifrado, firma incorrecta, límite de bytes/páginas/stream, symlink, archivo cambiado, `SourceRecord` ausente/rechazado, salida reparada inválida, cambio material de páginas, dependencia faltante, proceso que excede tiempo/memoria y limpieza de temporales. Ninguno habilita un bypass o entrenamiento por sí mismo.
- `DocumentIR` 1.1, vistas, manifiestos, `verify_run`, fallback y diagnóstico/recuperación opcionales siguen coherentes; suite de datos Python 3.13, import ligero, lock offline y `git diff --check`. Medir tiempo/RSS antes de declarar límites para producción.

## Riesgos y decisiones previas a la implementación

La transición entre preflight e identidad de `Source` es el cambio de contrato central; no marcar un PDF dañado como admisible sin evidencia ni crear un registro de fuente ficticio para la copia. Elegir qpdf o pikepdf y la retención de bytes reparados antes de fijar API pública; una copia temporal con solo hash ofrece trazabilidad, pero no verificación byte a byte posterior. La reparación estructural no garantiza que texto, páginas o mapeos Unicode sean correctos. No hay corpus PDF humano etiquetado para umbrales probabilísticos.
