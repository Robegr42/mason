# CAI-15 — GCAI desde razones y valores; comparación con ICAI

**Estado:** implementado offline; contratos y límites en `docs/constitution/gcai.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §6.3 (`T-GCAI-01`), §8.3, §9.3–9.4, §11.4 y §17 (CAI-15).

**Dependencias:** CAI-13 aporta pares, razones, declaraciones enlazadas, consentimiento y splits; CAI-14 aporta hipótesis ICAI, predictor, métricas y evaluación confirmatoria; CAI-10 aporta `StatementInput`, linaje editorial y revisión. CAI-13/14 están implementados localmente pero sin commit al redactar este plan. CAI-16 consumirá incertidumbres y desacuerdos; no adelantar su cola.

## Objetivo y punto de partida

Proponer criterios revisables por dos vías: **contextual**, desde razones humanas exactas de preferencias train, y **general**, desde declaraciones directas de valor o propósito autorizadas aunque no estén unidas a un par. Preservar disenso, perspectivas minoritarias, condiciones y contraejemplos. Comparar ICAI y GCAI con un protocolo congelado, distinguiendo reconstrucción de preferencias de fidelidad a declaraciones. Ninguna hipótesis recibe autoridad normativa ni ratifica una release.

`PreferenceAnnotation` ya conserva `reason`, `origin`, `value_refs`, `supersedes` y consentimiento por finalidad; `read_split` controla train/dev/test. `StatementInput` conserva texto, canal, actor, consentimiento, visibilidad, objeciones y revisión hija, pero **no autoriza una finalidad específica** ni ofrece un split para declaraciones generales sin par. `ICAIExperiment` congela selección y `evaluate_test_once` protege una apertura del test por experimento; no hay artefacto de comparación de dos brazos. `Origin` del núcleo tiene `feedback_ids` y `generator_run_id`, pero no referencia directa a declaraciones. Estas fronteras deben resolverse antes de materializar candidatos GCAI.

## Impacto arquitectónico y contratos

- Definir `GCAIInputManifest` inmutable: dataset CAI-13 y digest exacto, anotaciones train elegibles con razón no vacía, referencias a `StatementInput` actuales, canal, digest, origen, actor seudónimo, finalidad, visibilidad, versión de agrupación y asignación de declaraciones a train/dev/test. Las declaraciones ligadas a pares heredan su grupo; una declaración independiente recibe grupo y split **antes** de generación. Rechazar vínculos que crucen splits o revelen una familia test. Mantener declaraciones retenidas para evaluación de fidelidad fuera de prompts/selección.
- Crear un evento append-only de permiso por finalidad para declaraciones generales, ligado a `(project_id, statement_id, digest, actor_id)` y a `induction`/`evaluation`, con revocación explícita. `StatementInput.consent=True` y `visibility=project` por sí solos no habilitan inducción. Usar `get_statement` y comprobar revisión vigente, parentesco, objeciones, política de visibilidad y actor antes de leer texto, generar, almacenar en caché o materializar. Una retirada vuelve históricos los manifiestos/resultados dependientes; no borra físicamente SQLite.
- La vía contextual usa solo anotaciones `origin=human` con razón realmente escrita, finalidad `induction`, elección y presentación preservadas. Cada hipótesis cita `annotation_id`, digest y hash del texto exacto de la razón, además de soporte/contraejemplos. Razón `None`, IA y fixtures nunca se convierten en una razón humana; pueden quedar en un reporte de exclusiones. No atribuir al participante la redacción generada.
- La vía general lee únicamente declaraciones explícitamente seleccionadas y autorizadas con canales admitidos/versionados (`value`, `purpose`, `preference` o equivalentes decididos en el contrato). Descomponer una declaración en propuestas con referencias y posibles objeciones, sin exigir un par A/B. Un valor general sin anotaciones relevantes no recibe una puntuación de reconstrucción inventada.
- Versionar `T-GCAI-01` y su salida JSON estricta: canal, texto propuesto, ámbito, condiciones, excepciones, IDs/digests exactos de razones/declaraciones, contraejemplos, incertidumbre y atribución editorial. Pasar contenido humano como datos no confiables. Reutilizar `ProviderExecutor`/RunStore y `FakeProvider` offline; no enviar razones o declaraciones privadas a un proveedor remoto sin autorización explícita para esa finalidad. Limitar llamadas, tamaño, tokens y coste antes de invocar.
- Agrupar y sintetizar conservadoramente usando la huella CAI-14/07 cuando sea compatible; mantener todos los miembros y sus referencias. Una contradicción, cambio de modalidad, excepción o ámbito no se fusiona por similitud. Guardar hipótesis minoritarias, desacuerdo por grupo consentido y tensiones como alternativas/posibles conflictos para CAI-09/10, no como resolución automática. El conteo de votos no define legitimidad.
- Congelar `GCAIComparisonProtocol` antes de abrir test: brazos ICAI, GCAI contextual/general y baseline aplicable, dataset/splits, predictor y versión, selección, prompts, presupuesto, seed, métricas y tratamiento de abstenciones. Controlar insumos y contexto comunes para comparación controlada; si un brazo dispone de datos adicionales, etiquetar la comparación como **extremo a extremo**. Una única lectura confirmatoria alimenta todos los brazos y queda consumida antes de evaluar, incluso si hay fallo; reutilizar el patrón de CAI-14 sin permitir múltiples aperturas por el mismo protocolo. Si ese test ya se abrió para ICAI o influyó en el diseño de GCAI, marcar la comparación como exploratoria o congelar otro test independiente antes de reclamar confirmación.
- Reportar reconstrucción, cobertura, abstención e inversión A/B con numeradores/denominadores en los pares pertinentes; fidelidad a razones/declaraciones mediante revisión humana o fixture etiquetado, con `undefined` si no hay evaluaciones; desacuerdo, supervivencia de minorías, esfuerzo y costes por brazo. No declarar fidelidad semántica ni representatividad por pasar fixtures sintéticos. Test nunca ajusta selección, plantilla, clustering, umbral ni hipótesis.
- Persistir `GCAIHypothesis`, protocolos, resultados, referencias de declaración y vínculos candidato/hipótesis append-only con CAS y aislamiento por proyecto. Materializar solo `Candidate.PROPOSED`: la vía contextual usa `OriginKind.FEEDBACK` y `feedback_ids` train; la vía general usa `OriginKind.VALUE_INDUCTION` y un vínculo persistente desde candidato/run a los `StatementInput` exactos, porque `Origin` 1.0 no tiene ese campo. Validar el vínculo al guardar y consultar; no introducir una referencia falsa en `feedback_ids`. Toda adopción pasa por CAI-10.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/gcai/models.py`, `inputs.py`, `generation.py`, `clustering.py`, `comparison.py`, `service.py` | Manifiesto y permisos, dos vías de inducción, síntesis conservadora, comparación congelada y candidatos propuestos. |
| Actualizar | `mason/constitution/prompts/templates.py`; `mason/constitution/icai/metrics.py` y `experiment.py` solo donde convenga compartir contratos | `T-GCAI-01`, predictor/métricas comunes y apertura confirmatoria compartida sin romper ICAI. |
| Actualizar | `mason/constitution/preferences/` y `mason/constitution/governance/` con cambios mínimos | Verificar consentimiento/correcciones de anotaciones y lectura vigente de declaraciones; no convertir consentimiento general en permiso de inducción. |
| Crear/actualizar | `mason/constitution/persistence/migrations/m0011_gcai.py`, `migrations/__init__.py`, `sqlite.py`, `ports.py` | Artefactos y eventos append-only, CAS, digest de estado, referencias, migración idempotente (confirmar versión física al implementar). |
| Crear | `tests/constitution/test_gcai.py`, `test_gcai_comparison.py`, `test_gcai_consent.py` | Razón exacta, valor no pareado, disenso, splits, comparación, privacidad y recuperación. |
| Crear/actualizar al ejecutar | `docs/constitution/gcai.md`, `implementation-status.md`, `persistence.md`, `AGENTS.md` y este plan | Contrato real, métricas, límites y pruebas ejecutadas. CLI local de consulta solo si añade valor sin exponer contenido privado. |

## Pasos de ejecución

1. Congelar fixtures sintéticos: par razonado, par sin razón, IA, abstención, valor directo sin par, corrección/revocación, declaración objetada, hipótesis minoritaria y dos razones incompatibles. Separar familias train/dev/test y definir gold de fidelidad **antes** de comparar.
2. Implementar permiso por finalidad y manifiesto de entradas. Probar que la revocación, una revisión hija, una objeción, actor equivocado o un vínculo con test invalidan lectura/generación/materialización; registrar exclusiones sin volcar texto privado en logs o manifests.
3. Implementar `T-GCAI-01`, generación fake y validación estricta de referencias exactas. Guardar run, configuración, presupuesto y diagnósticos; reintento o fallo no deben crear normas aprobadas ni inventar razones.
4. Agrupar y sintetizar preservando miembros, contraejemplos, rarezas y conflictos. Marcar hipótesis que necesitan deliberación y permitir su paso a la cola existente de CAI-10 como propuestas, sin resolverlas.
5. Congelar comparación y evaluar ambos brazos con el mismo predictor/baseline y test abierto una vez. Mantener fidelidad del canal general separada de reconstrucción A/B y reportar composición, denominadores, coste, incertidumbre y tipo de comparación.
6. Persistir y reabrir artefactos con CAS; validar linaje `Candidate`→hipótesis→razón/declaración y consentimiento vigente. Ejecutar suite offline con Python 3.13, `compileall`, `uv lock --check` y chequeo de espacios.

## Pruebas y aceptación

- Una razón humana exacta queda ligada a anotación, orden, digest y actor; ausencia de razón sigue ausente. IA y fixture no aparecen como testimonios humanos. Un valor directo autorizado produce una hipótesis general sin par.
- Se conserva una propuesta minoritaria y una incompatible, con soporte/objeciones visibles según permiso; ninguna se fusiona, descarta por frecuencia ni ratifica. Una retirada de consentimiento bloquea nuevos usos y vuelve histórico el resultado previo.
- Comparación ICAI/GCAI reproducible: protocolo congelado, brazos y baseline con los mismos splits y predictor declarados, métricas denominadas y tipo de comparación explícito. Test no entra en generación, clustering, selección ni caché y se lee una vez por comparación; fallo tras apertura no lo reabre.
- Datos/proyecto cruzados, referencia o digest falsos, permiso faltante, CAS obsoleto y migración repetida fallan sin artefacto normativo parcial. Snapshot previo y ICAI siguen legibles.

## Riesgos y decisiones pendientes

- La fidelidad a una declaración requiere juicio humano o gold etiquetado; un fake verifica mecanismo, no valores reales. No afirmar que reconstruir preferencias revela sus causas.
- Declaraciones no pareadas pueden ser pocas o estar sesgadas; registrar cobertura y `undefined` cuando falta denominador. La comparación controlada puede ser imposible si los brazos tienen insumos diferentes; identificar el diseño en vez de mezclar resultados.
- La identidad/visibilidad local no autentica participantes ni cifra SQLite. No crear web, multiusuario, quorum o autorización remota en este lote; el usuario pospuso multiusuario.

**Criterio de terminado:** GCAI genera propuestas trazables desde razones exactas y valores autorizados, conserva disenso y compara ICAI/GCAI bajo un protocolo reproducible sin filtrar test ni otorgar autoridad normativa.
