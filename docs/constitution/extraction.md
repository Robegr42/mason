# Extracción explícita CAI-05

`mason.constitution.extraction.extract_explicit` consume una fuente y una revisión documental ya registradas, un `DocumentReader`, el repositorio/`RunStore`, la política de ejecución y un proveedor compatible con CAI-04. El flujo usa `T_EXT_01`, valida las citas con `verify_span` antes y después de la llamada, confirma `EvidenceSpan` y `Candidate` por bloque con CAS, y guarda un manifiesto JSON canónico local asociado al run raíz.

## Entradas y resultado

- La fuente debe tener permiso `constitutional_sources`; el proveedor requiere además opt-in por proyecto y `allow_remote_processing=True`, según el contrato vigente de CAI-04. El lector debe devolver exactamente la revisión indicada. El adaptador real de `DocumentIR` sigue pendiente; TXT/Markdown UTF-8 y lectores curados sintéticos son las rutas disponibles.
- La unidad actual es el bloque hoja completo. No se divide una regla de su condición o excepción. Un bloque que supera 10 000 caracteres se omite con `BLOCK_TOO_LONG`; no se trunca ni se declara leído. Un documento parcial se omite entero porque `verify_span` de CAI-03 todavía bloquea toda la revisión parcial.
- La plantilla actual está en español. Una fuente con idioma explícito distinto de `es` o `es-*` se omite como `UNSUPPORTED_LANGUAGE`; un idioma desconocido requiere revisión del usuario de la biblioteca y no se inventa.
- `ExtractionManifest` contiene IDs de proyecto, run, fuente y revisión; hashes de entrada, configuración y política; y un `BlockOutcome` por bloque hoja, con `processed`, `omitted` o `failed`, causa, span, candidatos y run hijo cuando existen. Sus totales se derivan de los outcomes. `complete` solo es verdadero cuando existe al menos un bloque y todos están procesados. El manifiesto no guarda texto de fuentes ni claves.
- Si ya existen candidatos apoyados en una revisión anterior de la misma fuente, `prior_candidate_ids` los señala para revalidación. El flujo no altera su estado ni borra resultados históricos.
- `save_manifest` escribe JSON canónico mediante archivo temporal y reemplazo atómico, con permisos `0600`; `load_run_manifest` comprueba identidad y digest contra `RunOutputRef` del `RunStore`. El llamador elige y protege el directorio de manifiestos. Un archivo sin run raíz vinculado no es evidencia de ejecución completa.

## Evidencia y candidatos

El harness genera `span_id` a partir de fuente, revisión, bloque y hash del texto, con offsets Unicode de bloque completo y excerpt exacto. `ProviderExecutor` valida el JSON y la referencia al span entregado; `verify_span` contrasta el contenido con el lector curado y la historia de permisos. La respuesta del modelo nunca puede fijar offsets, IDs ni autoridad.

Un resultado aceptado crea `Candidate` schema `1.1`, estado `proposed`, origen `document_explicit`, modalidad propuesta, ámbito textual, condiciones, excepciones, dudas y `generator_run_id` del run hijo que lo creó. Candidatos 1.0 siguen serializándose con sus campos y hash originales. La persistencia SQLite guarda JSON de entidad; no hizo falta migración física. Un nuevo run con la misma fuente y propuesta reutiliza los IDs de span/candidato y no duplica filas; el candidato reutilizado conserva su run de creación original.

Se aplican guardas conservadoras en español: se requiere una señal léxica de la modalidad citada; un ejemplo negativo o bloque de tipo `example`, `context` o `definition` no crea regla; una reserva explícita como `salvo` o `excepto` debe aparecer en `exceptions`, y una condición explícita en `conditions`. Si falta, el bloque queda `failed` con causa y no se confirma candidato. Estas guardas no prueban equivalencia semántica, alcance correcto ni ausencia de otras reservas. CAI-06 implementa la verificación independiente de evidencia (determinista y semántica opcional), las rutas opt-in de inferencia/valores y las sugerencias de vacío en `docs/constitution/verification.md`; la revisión humana o CAI-08 decidirá si una propuesta adquiere autoridad.

## Runs, pausas y fallos

El run raíz usa `kind=explicit-extraction`; cada bloque llamado al proveedor genera un run hijo de CAI-04. `max_blocks` permite pausar de forma explícita: los bloques restantes quedan `PENDING`, el manifiesto se guarda y el run pasa a `paused`. Invocar de nuevo con el mismo `run_id` exige ese estado, el manifiesto íntegro y los mismos hashes de entrada/configuración/política; después llama a `resume_run` de CAI-02 y procesa solo bloques pendientes. Un run `partial` o `completed` es terminal: para repetir se crea otro run.

Errores de autorización, presupuesto, proveedor, citas, permisos cambiados o CAS afectan al bloque correspondiente. El manifiesto queda parcial, y el lote de span/candidatos de ese bloque no se escribe a medias. Si falla la escritura del manifiesto, el run raíz se marca `failed`. La escritura del manifiesto y la transacción SQLite son dos recursos locales separados: una interrupción abrupta entre ambos puede dejar un run `running` y resultados confirmados sin manifiesto final. Ese caso requiere reconciliación manual; el loader no presenta el archivo huérfano como resultado completado.

## Relación con CAI-06

CAI-05 sigue siendo la única ruta que crea candidatos `document_explicit`; CAI-06 añade evaluaciones de evidencia separadas (`EvidenceAssessment`), rutas opt-in para `document_implicit` y `value_induction`, y `GapSuggestion` fuera del IR normativo. Una evaluación no cambia el estado del candidato y un valor no adquiere modalidad por defecto. La API, persistencia y límites están en `docs/constitution/verification.md`.

## Límites pendientes

- No hay adaptador de proveedor real ni `DocumentIR` real, OCR, CLI constitucional ni Task API.
- La selección usa bloques hoja completos; fragmentación segura de bloques largos, contexto entre bloques, tablas complejas y recuperación por sección requieren un lote posterior. `BLOCK_TOO_LONG` queda visible como cobertura incompleta.
- Las guardas léxicas son deliberadamente conservadoras y pueden rechazar formulaciones legítimas o mixtas. No afirman precisión ni recall; CAI-06 añade evaluación de fidelidad provisional y gold sintético, pero no calibración con documentos reales. Ver `docs/constitution/verification.md`.
- No hay recuperación automática tras una caída mientras el run está `running`; la reanudación segura implementada cubre pausas explícitas con manifiesto y digests coincidentes.
- Los presupuestos de CAI-04 se aplican por run hijo de proveedor. No hay todavía un presupuesto agregado de coste/tokens para toda la revisión documental.
