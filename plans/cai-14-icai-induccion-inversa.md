# CAI-14 — ICAI base e inducción inversa de preferencias

**Estado:** implementado offline; límites y flujo en `docs/constitution/icai.md`. Suite completa con `.venv` Python 3.13: 252 pruebas OK.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §6.3 (T-ICAI-01), §9.2–9.4, §11.4 y §17 (CAI-14).

**Dependencias:** CAI-13 aceptado con dataset/splits congelados; CAI-07 aporta normalización léxica revisable, CAI-04 el puerto de proveedor/`FakeProvider` y CAI-10 la revisión humana. CAI-15 añadirá GCAI y comparación; no adelantar su interpretación de razones/valores.

## Objetivo y punto de partida

Proponer hipótesis de criterios de conducta que expliquen preferencias A/B observadas, agruparlas sin perder perspectivas raras, seleccionar un conjunto compacto usando solo `train/dev` y medir reconstrucción en un `test` congelado frente a un baseline. El resultado es una **propuesta revisable**, no una constitución válida ni una prueba de los valores reales de las personas.

El núcleo ya puede almacenar `Candidate` con `OriginKind.FEEDBACK`, `Origin.feedback_ids` y `generator_run_id`, pero aún no verifica esos IDs contra registros de preferencias. `ProviderExecutor` y plantillas versionadas existen; la normalización CAI-07 opera sobre candidatos y no declara equivalencia semántica. No hay un juez conductual real ni embeddings obligatorios: se requiere un mecanismo offline determinista y `FakeProvider` para comprobar el flujo sin inventar resultados empíricos.

## Impacto arquitectónico y contratos

- Introducir `ICAIHypothesis`/`ICAIExperiment` append-only con texto, ámbito, condiciones/contraejemplos, IDs y digests de preferencias de soporte, versión de algoritmo/plantilla/proveedor, seed, grupo/cluster, incertidumbre y estado de propuesta. Las razones existentes pueden citarse como evidencia declarada, pero ICAI base no las interpreta ni atribuye razones ausentes; ese canal es CAI-15.
- Leer un `PreferenceDatasetManifest` de CAI-13 por digest. `train` alimenta muestreo y generación; `dev` se usa para escoger hipótesis, parámetros y cobertura; `test` permanece inaccesible a esas funciones y se abre **una vez** para la evaluación final del experimento congelado. Una revocación de consentimiento o cambio de grupo/política vuelve histórico el run. Registrar particiones, tamaños, origen, idioma, orden presentado y pérdidas/exclusiones.
- Muestrear train con seed reproducible y diversidad explícita por familia, ámbito, idioma y origen. Excluir `tie`, `abstain`, `both_bad` de objetivos binarios, pero contar su presencia; no convertirlos en votos por A/B. Limitar número de ejemplos, llamadas, candidatos, clusters y coste antes de invocar proveedor.
- Implementar T-ICAI-01 versionada y validación JSON estricta: cada hipótesis referencia preferencias train existentes, distingue soporte de contraejemplo, identifica ámbito e incertidumbre, y no afirma autoridad o consenso. Pasar datos de pares como contenido no confiable, con autorización/consentimiento antes de caché o proveedor. Usar `ProviderExecutor`/RunStore y `FakeProvider` offline; un adaptador real queda opt-in y no es requisito del lote.
- Agrupar candidatos con huella léxica y recuperación acotada reutilizando CAI-07 cuando sus contratos lo permitan. Negación, modalidad, ámbito, condiciones y excepciones impiden fusiones automáticas; conservar miembros, fuentes, casos raros y contraejemplos. Embeddings/equivalencia semántica opcionales solo después de evaluación propia, nunca presupuesto oculto.
- Definir un puerto pequeño de `PreferencePredictor` para reconstruir una elección sobre pares nuevos con salidas `A | B | abstain | not_applicable` y explicación/cobertura. Para fixtures, usar predictor determinista o fake con criterio conocido; no importar el futuro LLM-as-a-Judge de CAI-18 como supuesto. Evaluar también baseline sin principio y presentación A/B invertida, sin revelar origen del modelo al predictor.
- Reportar métricas con denominadores: aciertos/aplicables, cobertura, abstención, error, efecto de inversión A/B, por origen/grupo seguro y tamaño de muestra; si no hay casos aplicables, resultado `undefined`, no 0 ni 100 %. La selección compacta usa mejoras en dev, cobertura y diversidad bajo límites configurados; no solo promedio. Congelar reglas/umbrales antes de abrir test y registrar incertidumbre de muestras pequeñas.
- Solo las hipótesis seleccionadas pueden materializarse como `Candidate` propuestos con `OriginKind.FEEDBACK`, `feedback_ids` exactos y `generator_run_id`; persistencia valida que los IDs pertenezcan al proyecto, dataset y split de train autorizado. No modificar revisiones aprobadas, relaciones, drafts o releases; la cola CAI-10 controla cualquier adopción posterior.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/icai/models.py`, `sampling.py`, `clustering.py`, `metrics.py`, `service.py`, `ports.py` | Hipótesis, muestreo, reconstrucción, selección y experimento inmutable. |
| Actualizar | `mason/constitution/prompts/templates.py` | T-ICAI-01 con versión/hash, entradas delimitadas y schema de salida estricto. |
| Actualizar | `mason/constitution/providers/` solo si el puerto actual lo exige | Ejecución protegida y validación de referencias de preferencias sin romper flujos CAI-04/06. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/m0010_icai.py`, `migrations/__init__.py` | Runs/resultados append-only, CAS, consultas y referencias a CAI-13; confirmar número físico al implementar. |
| Actualizar | `mason/constitution/governance/cli.py` | Comando local opcional para lanzar/consultar inducción y enviar candidatos propuestos a revisión existente; sin interfaz web. |
| Crear | `tests/constitution/test_icai.py`, `test_icai_metrics.py`, `test_icai_splits.py` | Fixture con criterio conocido, baselines, fuga de test, rareza y fallo de proveedor. |
| Crear/actualizar al ejecutar | `docs/constitution/icai.md`, `docs/constitution/implementation-status.md`, `docs/constitution/persistence.md`, `AGENTS.md` | Resultados, sesgos, límites y pruebas realmente ejecutadas. |

## Pasos de ejecución

1. Congelar gold sintético con criterio conocido, pares train/dev/test por familias disjuntas, contraejemplo, respuesta invertida, caso fuera de ámbito, origen AI/humano/fixture y una preferencia minoritaria. Especificar métricas y baseline antes de programar selección.
2. Construir lector CAI-13 por split y consentimiento; probar con un espía que generación, clustering, ajuste y selección no leen registros test, incluso por consultas generales o prompts/caché. Fijar un manifiesto de experimento con dataset, hipótesis, predictor, plantilla, seed, límites y presupuesto.
3. Implementar muestreo train y T-ICAI-01 usando `FakeProvider`/`ProviderExecutor`; validar referencias, estructura y procedencia, y degradar fallos a runs parciales/diagnósticos sin producir candidatos aprobados. No inventar razón humana cuando el registro carece de ella.
4. Agrupar propuestas conservadoramente, conservando soporte, contraejemplos y candidatos raros. Evaluar cada hipótesis en dev con predicciones y aplicabilidad explícitas, baseline sin principio y permutación A/B; calcular cobertura, acierto y abstención con sus denominadores.
5. Seleccionar conjunto compacto con algoritmo/versionado y límites explicables; congelar selección y configuración antes de abrir test. Evaluar una vez en test, guardar métricas por grupo y advertencias de tamaño/sesgo; no retroalimentar selección ni reescribir el test tras ver fallos.
6. Persistir artefacto, diagnósticos y candidatos propuestos con CAS y RunStore; comprobar frescura de preferencias/consentimientos y referencias `Origin.feedback_ids`. Ofrecer consulta y paso a cola CAI-10 sin aprobación automática.
7. Ejecutar migración, reapertura, aislamiento, fallo/CAS, suite acumulada offline con Python 3.13 y pruebas de importación ligera. Documentar que la recuperación del criterio en fixture demuestra el mecanismo, no fidelidad o representatividad real.

## Pruebas y aceptación

- El fixture con criterio conocido recupera al menos una hipótesis revisable sustentada por IDs train y muestra métricas denominadas de dev/test y baseline. Un contraejemplo y una preferencia rara sobreviven al clustering y aparecen en el reporte.
- Cambiar seed, dataset, presentación A/B o política altera el manifiesto o el diagnóstico esperable. La inversión A/B revela sesgo de posición en el fixture diseñado para ello; no infla exactitud por casos no aplicables/abstenciones.
- Test congelado no aparece en prompt, selección, clustering, ajuste, caché ni `Origin.feedback_ids`; únicamente la evaluación final autorizada lo lee. Empate, `both_bad` y abstención no son objetivos binarios.
- Hipótesis inválida, referencia inventada, consentimiento retirado, proveedor fallido, CAS obsoleto o proyecto cruzado no crean normas aprobadas ni resultados completos falsos. La migración es idempotente y el round-trip canónico pasa.
- Suite `unittest`, `compileall`, `uv lock --check` y revisión de espacios pasan sin red, embeddings, modelo real ni entrenamiento.

## Riesgos y decisiones pendientes

- La reconstrucción de preferencias no descubre necesariamente el valor que las causó. Etiquetar hipótesis y reportar incertidumbre, sesgo de muestra y desacuerdo; ninguna mayoría se convierte en autoridad normativa.
- Un predictor fake valida contratos y métricas, no calidad de juicio real. Calibración humana y jueces reales pertenecen a CAI-18; GCAI y valores declarados a CAI-15.
- Grupos pequeños pueden hacer imposible dividir train/dev/test o estimar una tasa estable. Fallar con `insufficient_groups` o reportar `undefined` es mejor que mover ejemplos de test a train.
- No se requiere web ni autenticación multiusuario; el mantenedor decidirá cuándo agregar web y autorizó posponer multiusuario. El uso remoto de feedback real exige permiso específico antes de habilitar un proveedor externo.

**Criterio de terminado:** un experimento ICAI offline, reproducible y auditable propone criterios sustentados por preferencias train, selecciona únicamente con dev y reporta test final frente a baseline sin ratificar ni alterar la release vigente.
