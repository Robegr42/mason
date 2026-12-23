# CAI-05 — Extracción explícita y cobertura documental

**Estado:** implementado con límites; ver `docs/constitution/extraction.md` para pruebas y límites reales.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §4, §5, §6.1–6.3 y §17 (CAI-05); `docs/constitution/sources.md`; `docs/constitution/providers.md`.

**Dependencias:** CAI-03 implementado con límites y CAI-04 completado. El lector real de `DocumentIR` y el proveedor real siguen pendientes; el lote debe poder ejecutarse y probarse con TXT/Markdown UTF-8, lectores sintéticos y `FakeProvider`.

**Resultado esperado:** extraer únicamente disposiciones documentales expresas, conservar modalidad, ámbito propuesto, condiciones, excepciones y citas verificadas, crear candidatos pendientes de revisión y producir un manifiesto que distinga cobertura completa, parcial y fallida.

## Objetivo y frontera

Orquestar el inventario de CAI-03, `T_EXT_01` y `ProviderExecutor` de CAI-04, y la persistencia transaccional de CAI-02. El proveedor propone texto y referencias; el harness selecciona unidades de texto, construye o recupera `EvidenceSpan`, verifica offsets, hashes y permisos contra el lector documental, decide qué se persiste y registra lo que quedó sin procesar. La salida no asigna autoridad, no aprueba principios y no afirma exhaustividad por una llamada exitosa al modelo.

La verificación semántica independiente, la extracción implícita, los valores y los gaps pertenecen a CAI-06. La normalización y deduplicación semántica pertenecen a CAI-07. Este lote sí debe aplicar salvaguardas deterministas contra pérdidas evidentes de una condición o excepción y mandar los casos dudosos a revisión; no declarará fidelidad semántica completa.

## Contratos existentes y decisión de compatibilidad

- `mason.constitution.sources.bridge` ofrece `DocumentReader`, `CuratedDocument`, `Block`, `inventory` y `verify_span`; actualmente `verify_span` bloquea el documento completo si `inventory` es parcial. CAI-05 registrará esos bloques como omitidos con causa y no afirmará haberlos leído. La mejora de verificación por bloque de un documento parcial requiere un cambio explícito del contrato de CAI-03 y pruebas de integridad; no se simula mediante bypass.
- `T_EXT_01` ya fija el esquema JSON con `statement`, `modality`, `scope`, `conditions`, `exceptions`, `citations` y `doubts`. `ProviderExecutor.execute` devuelve `validated_payload` y registra el run, pero su validación de citas contra los spans entregados no sustituye `verify_span` sobre el documento curado.
- `Candidate` v1.0 guarda formulación, tipo, modalidad, origen y códigos diagnósticos; no tiene campos para ámbito textual, condiciones, excepciones ni dudas textuales. Antes de persistir resultados de CAI-05, introducir una revisión versionada del contrato de `Candidate` que almacene esos cuatro datos de forma estructurada. Mantener lectura de registros v1.0, serialización estricta por versión y hashes canónicos estables de registros históricos. No esconder condiciones/excepciones en `suggested_statement`, `rationale` o códigos de diagnóstico. Documentar la migración de esquema y el efecto sobre `ConstitutionRepository`, snapshots y SQLite antes de activarla.
- `Origin(kind=document_explicit, evidence_span_ids=..., generator_run_id=...)` vincula cada candidato con citas verificadas y run. Una cita del proveedor solo puede referirse a un span incluido en la solicitud y verificado para el proyecto y revisión actuales; el proveedor no define IDs, offsets, autoridad o permisos.

## Impacto arquitectónico y archivos previstos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/extraction/` | Segmentación conservadora, selección de unidades, orquestación del fake/proveedor, conversión validada a candidatos y errores tipados. |
| Crear | `mason/constitution/extraction/manifest.py` | Manifiesto canónico por proyecto, run, fuente/revisión y bloque: elegible, procesado, omitido, fallido, causa, IDs de spans/candidatos y digests de entrada/configuración. |
| Actualizar | `mason/constitution/core/models.py`, `serialization.py`, `validation.py` y schema | Versión nueva de `Candidate` para ámbito propuesto, condiciones, excepciones y dudas, con lectura compatible de v1.0. |
| Actualizar | `mason/constitution/persistence/` | Persistencia inmutable y consulta del nuevo contrato/manifiesto, CAS con candidatos y spans, migración idempotente si cambia el esquema físico. |
| Ajustar si hace falta | `mason/constitution/prompts/` | Revisión versionada de `T_EXT_01` solo si las pruebas muestran una incompatibilidad real; preservar plantilla y hash previos. |
| Crear | `tests/constitution/test_extraction.py` y fixtures sintéticos | Casos gold, negativos, permisos, integridad, cobertura, persistencia y reanudación. |
| Actualizar al ejecutar | `docs/constitution/extraction.md`, `core-schema-v1.md`, `implementation-status.md` y `AGENTS.md` | Semántica del contrato, límites y evidencia de verificación. |

No añadir CLI, Task API, OCR, dependencias de modelos ni servicio de inferencia para este lote. La ruta de `DocumentIR` real se incorporará cuando exista `mason.data`, mediante el puerto de CAI-03.

## Pasos de ejecución

1. Fijar fixtures gold sintéticos antes de implementar: obligación con excepción en la misma frase, prohibición condicionada, permiso expreso, párrafo descriptivo, ejemplo negativo que contiene un imperativo, cita inexistente, documento parcial y fuente sin autorización. Definir el resultado estructurado y la cobertura esperada de cada uno.
2. Versionar `Candidate` y su lectura/escritura persistente. Verificar round-trip de registros nuevos y antiguos, que una condición/excepción no desaparezca al serializar, que el digest de datos v1.0 permanezca igual y que un lector nuevo detecte versiones desconocidas. Conservar `status=proposed`; no crear `PrincipleRevision` automáticamente.
3. Inventariar fuentes aceptadas y autorizadas para la finalidad constitucional. Rechazar o marcar como omitido todo documento sin texto, parcial o con revisión/hash inconsistente. Segmentar solo bloques completos en unidades coherentes: no separar encabezado de su lista, definición de su uso, ni condición o excepción de la disposición a la que modifica. Preservar el bloque, el contexto y offsets exactos; registrar incluso las unidades que se decida no enviar al proveedor.
4. Crear los `EvidenceSpan` de entrada desde texto real con offsets Unicode base cero y fin exclusivo, digests y localizadores de CAI-03. Verificarlos contra `DocumentReader` y repositorio antes de construir `source_spans_json`. Usar IDs deterministas por fuente, revisión, bloque y rango para que la repetición del mismo run no duplique evidencia. La fuente se serializa como dato delimitado, sin convertir texto hostil en instrucciones.
5. Ejecutar `T_EXT_01` por unidad o ventana coherente mediante `ProviderExecutor`, con límites, política, cache y `RunStore` existentes. Un fallo de presupuesto, cancelación, JSON o proveedor marca la unidad correspondiente como fallida y no crea candidatos. Conservar la identidad de plantilla, proveedor, configuración y hashes en el manifiesto; no duplicar controles de red/coste de CAI-04.
6. Convertir cada respuesta validada a `Candidate` solo después de `verify_span` para todas sus citas. Comprobar que modalidad y contenido normativo sean explícitos, que condición/excepción textual se conserve en campos propios y que las dudas queden visibles para revisión. Si una regla propuesta elimina un `salvo`, `excepto`, `si` u otra reserva presente en su evidencia, ponerla en cuarentena con diagnóstico o rechazarla; usar pruebas gold y reglas conservadoras sin presentar esa comprobación como verificador semántico completo. Un texto descriptivo o ejemplo negativo produce lista vacía o diagnóstico, nunca una obligación por defecto.
7. Confirmar spans y candidatos mediante `ConstitutionRepository.commit` con `expected_revision` y manifiesto vinculado al run. Si hay `STALE_REVISION`, no mezclar resultados con una fuente o política nueva: releer y revalidar o fallar de forma explícita. Una fuente revisada deja los resultados anteriores como históricos; el nuevo procesamiento genera referencias a la revisión nueva y señala los candidatos previos que requieren revalidación, sin borrarlos.
8. Cerrar el manifiesto con totales verificables de fuentes, bloques y unidades elegibles/procesadas/omitidas/fallidas, spans y candidatos, y causas por elemento. Solo declarar cobertura completa cuando todas las unidades elegibles del inventario terminaron y no hubo partes omitidas, ambiguas o fallidas. La reanudación usa los digests de `RunStore` y la identidad de cada unidad, sin reusar checkpoints con entradas, permisos o política distintos.

## Pruebas y aceptación

- Con `FakeProvider` offline y un TXT sintético, una obligación con `salvo` produce un `Candidate` propuesto con modalidad, condición/excepción y cita exacta persistidas; repetir con idéntica entrada no duplica spans ni candidatos. El manifiesto muestra cobertura completa solo si todas las unidades terminaron.
- Texto descriptivo, una definición aislada y un ejemplo negativo no generan candidatos normativos; el conteo de unidades procesadas sigue reflejándolos. Una respuesta sin cita, con cita inventada, span de otra revisión o excerpt alterado no crea candidato.
- Documento parcial/sin texto, fuente no autorizada, permiso remoto ausente para proveedor remoto y cambio posterior de permisos quedan bloqueados antes de generar; el manifiesto conserva la causa y jamás dice `complete`.
- Una condición o excepción omitida, modalidad invertida o ámbito más amplio que la evidencia queda rechazada o marcada para revisión con diagnóstico. La comprobación determinista no sustituye la verificación de fidelidad de CAI-06.
- Fallo de proveedor, presupuesto, cancelación y escritura CAS obsoleta no dejan candidatos a medio guardar ni manifiestos falsamente completos. Una reanudación con digest de entrada/configuración/política distinto falla.
- JSON canónico y round-trip de `Candidate` nuevo y legado; versión desconocida rechazada, migración SQLite idempotente y eventos/snapshots históricos legibles. `unittest` completo con Python 3.13, sin red ni modelos; importación ligera de contratos/núcleo.

## Riesgos y límites

- El schema de `T_EXT_01` valida forma y citas, no fidelidad semántica. Los falsos positivos y las reservas implícitas requieren revisión humana y CAI-06.
- La garantía de integridad de un lector curado no-UTF-8 depende de su adaptador; hasta tener `DocumentIR` real, las pruebas usan un lector sintético y la ruta TXT/Markdown cuya integridad CAI-03 comprueba localmente.
- El contrato actual bloquea un documento parcialmente extraído en su totalidad. El manifiesto hace visible esa limitación; ampliar el procesamiento parcial exige primero un contrato seguro de verificación por bloque.
- Cambiar `Candidate` afecta lectores y snapshots existentes. La compatibilidad por versión y la migración son condición de aceptación, no tareas para posponer después de persistir los primeros resultados.

## Criterio de terminado

El extractor offline procesa fuentes permitidas, conserva de forma persistente condiciones, excepciones, ámbito y dudas junto a su evidencia exacta, rechaza citas inventadas y ejemplos no normativos, y informa cobertura real aun ante documentos parciales o fallos. Los registros históricos siguen legibles. Ningún candidato se considera aprobado, autoridad asignada o release ratificada.

## Evidencia de ejecución

- `Candidate` 1.1 conserva ámbito, condiciones, excepciones y dudas en JSON canónico; SQLite lee snapshots con candidatos nuevos y legados sin migración física. Los hashes de `Candidate` 1.0 permanecen iguales.
- `mason/constitution/extraction/` verifica spans, ejecuta `T_EXT_01`, confirma spans/candidatos por bloque con CAS, guarda un manifiesto canónico sin texto fuente y permite pausa/reanudación explícita con digests coincidentes. Señala candidatos de revisiones previas para revalidación.
- Suite completa: 96 pruebas `unittest` OK con Python 3.13 y `-W error::ResourceWarning`; `compileall`, `uv lock --check` y `git diff --check` correctos. Los límites de fidelidad semántica, recuperación tras caída, segmentación de bloques largos y presupuesto agregado están en `docs/constitution/extraction.md`.
