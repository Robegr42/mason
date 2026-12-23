# CAI-06 — Verificación de evidencia, inferencia y valores

**Estado:** implementado con límites; evidencia en `docs/constitution/verification.md` y suite acumulada (120 pruebas offline con Python 3.13). Queda pendiente calibración con gold humano/proveedor real e inducción desde feedback/`StatementInput`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §4.2–4.3, §5.1–5.2, §6.1–6.4 y §17 (CAI-06); `docs/constitution/extraction.md`.

**Dependencia:** CAI-05 implementado con límites en el árbol de trabajo. Al ejecutar este plan, comprobar que sus cambios estén integrados y que la suite acumulada pase. CAI-03 aporta `verify_span`, CAI-04 aporta `ProviderExecutor`/`FakeProvider` y CAI-02 aporta SQLite, CAS y `RunStore`.

**Resultado esperado:** evaluaciones de fidelidad vinculadas a versiones exactas de candidatos y evidencias; extracción documental implícita y de valores claramente etiquetada; sugerencias opcionales de vacíos que nunca se convierten en reglas por ausencia de evidencia.

## Objetivo

Separar tres preguntas que el extractor explícito no resuelve: si una evidencia realmente sostiene la formulación, qué principios son solo inferencias y qué valores se sugieren a partir de declaraciones documentales. El verificador puede producir un juicio auditable, no una ratificación. Los resultados de un proveedor falso son fixtures de contrato y no demuestran fidelidad de documentos reales.

## Impacto arquitectónico y contratos

- Reutilizar `Candidate` 1.1 y `OriginKind.DOCUMENT_EXPLICIT`, `DOCUMENT_IMPLICIT` y `VALUE_INDUCTION`. `ContentType.VALUE` representa un valor, con `suggested_modality=None` salvo que el propio texto formule una modalidad expresa y se procese por la ruta correspondiente. No hacer pasar un valor abstracto por una obligación. `rationale` puede contener una justificación breve, sin traza privada del modelo.
- Crear un `EvidenceAssessment` inmutable con `assessment_id`, `project_id`, `candidate_id` y digest canónico de su versión, IDs/digests de spans y revisiones, `verdict` (`supported`, `partially_supported`, `contradictory`, `insufficient`, `requires_context`), método/plantilla/proveedor/run, comprobaciones de modalidad, ámbito, condiciones y excepciones, motivo breve, incertidumbre y fecha. Una evaluación posterior crea otro registro; no modifica ni aprueba el candidato.
- El comprobador literal y de permisos es requisito previo. Solo el harness obtiene el texto de `DocumentReader`, ejecuta `verify_span` y construye la petición. El verificador semántico es configurable y debe usar una plantilla versionada `T_VERIFY_01` distinta de `T_EXT_01`; registrar si comparte proveedor/modelo con el extractor para no confundir concordancia de un mismo modelo con confirmación independiente. La salida `supported` del modelo sigue siendo provisional hasta evaluación gold o revisión humana.
- Para inferencia y valores, exigir spans indirectos verificados y conservar `origin.kind`, ámbito, dudas y relación entre evidencia y afirmación. Si la evidencia es insuficiente, guardar evaluación/diagnóstico y pregunta de revisión, sin crear una norma directa. Los inputs de participantes y `StatementInput` no existen aún en el checkout: esta entrega cubre documentos autorizados y deja la inducción a partir de feedback para el lote correspondiente.
- Representar gaps en un tipo separado `GapSuggestion` (`topic`, `scope`, `question`, fuentes/ámbitos inspeccionados, cobertura `known/partial/unknown`, motivo y run). No usar `Candidate` ni `PrincipleRevision` para una ausencia. La opción queda desactivada por defecto y nunca infiere que el silencio documental equivale a permiso, prohibición u obligación.
- Persistir evaluaciones y gaps como registros append-only consultables por proyecto, candidato, fuente y run. Extender los puertos de CAI-02 y añadir la siguiente migración física SQLite, idempotente y compatible con almacenes existentes. Confirmar candidatos inferidos, spans y evaluaciones con CAS; comprobar referencias cruzadas por proyecto, revisión y digest. `ConstitutionSnapshot` puede seguir centrado en entidades normativas, pero los nuevos registros deben ser exportables y verificables de forma canónica.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/extraction/verification.py` y `models.py` | Comprobaciones deterministas y contrato versionado de `EvidenceAssessment`/`GapSuggestion`. |
| Crear | `mason/constitution/extraction/implicit.py`, `values.py`, `gaps.py` | Rutas separadas y opt-in para inferencia, valores y vacíos; referencias y cobertura. |
| Actualizar | `mason/constitution/prompts/templates.py` | `T_VERIFY_01` y esquemas/plantillas versionadas para las rutas que invoquen un proveedor. Mantener `T_EXT_01` y su hash anteriores. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/` | Consultas, escrituras append-only y migración; aislamiento de proyecto y CAS. |
| Crear | `tests/constitution/test_verification.py`, `test_implicit_values.py` | Gold sintético, contraejemplos, permisos, estados de evidencia y persistencia. |
| Actualizar al ejecutar | `docs/constitution/verification.md`, `implementation-status.md`, `AGENTS.md` | API real, límites, estado y evidencia de pruebas. |

No añadir proveedor real, embeddings, OCR, CLI constitucional, Task API ni aprobación de actores para resolver este lote.

## Pasos de ejecución

1. Congelar un conjunto gold sintético con: obligación respaldada; misma cita literal pero formulación más amplia; modalidad invertida; excepción omitida; contradicción; evidencia insuficiente; bloque que requiere definición/contexto; valor declarado; inferencia plausible pero no explícita; documento parcial y ausencia de fuentes. Etiquetar origen y respuesta esperada antes de ajustar plantillas.
2. Definir schema/serialización estrictos de `EvidenceAssessment` y `GapSuggestion`, con IDs estables y digest de candidato/revisión fuente. Diseñar el vínculo a candidatos existentes 1.0/1.1 sin cambiar su JSON histórico. Una edición posterior del candidato deja la evaluación previa como histórica y exige nueva evaluación.
3. Implementar una primera capa determinista: resolver todas las fuentes/spans del candidato, comprobar identidad de proyecto, permiso vigente, revisión, offsets y hash mediante CAI-03; comparar modalidad, condiciones y excepciones evidentes sin declarar equivalencia semántica. Falta de texto, span inválido o fuente parcial produce `insufficient`/`requires_context` o error tipado, nunca `supported`.
4. Añadir `T_VERIFY_01` con JSON estricto y motivo breve. Invocar el verificador mediante `ProviderExecutor` con presupuesto/autorización de CAI-04, un run distinto al de extracción y caché ligada a candidato exacto, spans, plantilla, política y modelo. Combinar comprobaciones deterministas y juicio semántico: una contradicción o cita inválida no puede ser elevada a `supported` por el modelo.
5. Implementar rutas opt-in para inferencia documental y valores. Reusar inventario y spans de CAI-05; conservar evidencia indirecta, idioma/ámbito y cobertura. Crear `Candidate` propuesto con `OriginKind.DOCUMENT_IMPLICIT` o `VALUE_INDUCTION` solo cuando exista soporte textual identificable, y adjuntar evaluación o diagnóstico. No asignar autoridad, modalidad inventada o `approved`.
6. Implementar gaps opcionales desde una matriz explícita de temas × fuentes/ámbitos revisados. Emitir únicamente `GapSuggestion` con pregunta, alcance y cobertura; si una fuente está parcial o sin texto, registrar `unknown`. No convertir una lista vacía de candidatos en un principio nuevo.
7. Añadir persistencia y consultas con migración física secuencial. Hacer append-only de evaluaciones/gaps, CAS en escrituras asociadas a candidatos, rechazo de referencias obsoletas o de otro proyecto y recuperación tras reabrir SQLite. Runs parciales y errores no deben producir juicios positivos silenciosos.
8. Medir en gold precisión/recall de extracción y distribución de veredictos por origen, con muestra e incertidumbre. Reportar por separado comprobación literal, juicio del proveedor y revisión humana; no publicar una tasa de fidelidad real a partir de fixtures fake.

## Pruebas y aceptación

- Una cita exacta puede resultar `partially_supported` o `contradictory` cuando la formulación cambia modalidad, amplía ámbito o elimina una excepción. `supported` requiere fuente verificable y no promueve estado del candidato.
- Un candidato explícito de CAI-05, uno implícito y uno de valor son distinguibles al serializar, consultar y reabrir la base. El implícito nunca queda etiquetado `document_explicit`; un valor no se convierte por defecto en `obligation`.
- Documento parcial, texto ausente, permiso revocado, fuente de otro proyecto, span adulterado y candidato editado bloquean evaluación positiva o escritura obsoleta. La incertidumbre y necesidad de contexto permanecen visibles.
- Gaps desactivados no generan registros. Activados, producen una pregunta con cobertura; un tema sin fuentes produce `unknown` y cero candidatos normativos.
- Respuesta JSON inválida, proveedor no autorizado, presupuesto agotado, cancelación y error CAS dejan run/diagnóstico consultable sin candidatos aprobados ni evaluación positiva fabricada.
- Migración idempotente desde SQLite físico v1, round-trip canónico y consulta tras reapertura. Suite `unittest` acumulada con Python 3.13 y `FakeProvider`, sin red ni imports pesados al cargar núcleo/extracción.

## Riesgos y decisiones al implementar

- Un verificador LLM puede compartir sesgos con el extractor. Registrar identidad y grado de independencia; calibrar con gold humano y conservar la posibilidad de `insufficient` y `requires_context`.
- El lector curado no UTF-8 sigue siendo frontera de confianza; la integridad del adaptador real `DocumentIR` y el tratamiento seguro por bloque de documentos parciales requieren trabajo propio.
- La semántica de autoridad/roles aún no está definida. Este lote no introduce una política de aprobación ni transforma veredictos en decisiones humanas.
- La matriz de gaps debe ser explícita y versionada; cobertura parcial o desconocida impide conclusiones sobre ausencia normativa.

## Criterio de terminado

Existe un registro verificable por candidato y versión, se distinguen propuestas explícitas, implícitas y de valor, y las sugerencias de vacío quedan fuera del IR normativo. El gold detecta cita literal insuficiente, excepción perdida y texto contradictorio; ningún resultado automático ratifica una norma.
