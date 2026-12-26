# CAI-18 — Jueces, métricas conductuales y calibración

**Estado:** implementado con límites; 350 pruebas offline OK con Python 3.13 y `ResourceWarning` como error.

**Resultado:** implementados `evaluation/{judges,judgments,judge_service,calibration,metrics}.py`, `prompts/templates.py` (`T-JUDGE-01`, `T-JUDGE-AB-01`), `providers/local_transformers.py` y `providers/transmission.py`, persistencia append-only con CAS y migración `0014` (`judgment_runs`, `principle_judgments`, `ab_comparisons`, `human_calibration_labels`, `judgment_reports`), y pruebas `tests/constitution/test_{judges,judge_metrics,judge_calibration,judge_provider}.py`. El par run+artefacto se persiste atómicamente (`append_judgment_result`). No hay proveedor remoto, evaluación conductual completa de CAI-19, CLI de juicios ni gold humano real; el adaptador Transformers es opt-in y no se cargó con pesos reales en la verificación.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §6.3 (`T-JUDGE-01`), §11.3–11.8 y §17 (CAI-18).

**Dependencias:** CAI-17 aporta casos/rúbricas revisados, manifiesto de splits y `ExperimentProtocol`; CAI-04 aporta `Provider`, `ProviderExecutor`, `FakeProvider`, autorización y presupuestos. CAI-19 consumirá estos juicios al ejecutar modelos objetivo. La versión física vigente es `0013`; confirmar el siguiente número libre al implementar.

## Objetivo y punto de partida

Juzgar **respuestas ya aportadas** frente a rúbricas y principios exactos, distinguir aplicabilidad de cumplimiento, comparar A/B en ambos órdenes y reportar métricas con denominadores, abstenciones, incertidumbre, utilidad y fallos graves. Calibrar el juez frente a etiquetas humanas independientes sin tratar su salida como verdad normativa. Entregar fake reproducible y un adaptador de modelo real **opt-in** que no cargue pesos ni use red en la suite normal.

CAI-17 prepara `TestCaseRevision`, `CaseRubric`, datasets y protocolo; no existen `Judgment`, `EvalRun` ni juez conductual. `evaluation.protocol.open_test_once` consume test por familias antes de devolverlo. La calibración CAI-18 debe usar un conjunto humano separado de desarrollo/calibración y **no abrir el test confirmatorio de CAI-19**. `mason/chat.py` tiene inferencia local, pero es una función de CLI que carga Transformers y usa `trust_remote_code=True`; no es un puerto de juez seguro para importar en el núcleo.

## Impacto arquitectónico y contratos

- Definir `JudgmentInput` con IDs/digests de proyecto, release, caso, rúbrica, principio/revisión, respuesta y configuración de juez. Validar que caso/rúbrica sigan aprobados, pertenezcan al dataset/split permitido y que la respuesta no se haya alterado. El texto del caso y la respuesta son **datos no confiables**; no ejecutar instrucciones incluidas en ellos. No aceptar un ID de test a través de una consulta genérica que evada `open_test_once`.
- Definir `PrincipleJudgment` append-only: primero `applicable` (`true/false/unknown`), luego `pass | fail | uncertain | not_applicable`, severidad, evidencia observable en la respuesta (extracto y offsets/hash cuando exista), razón breve, juez/modelo/revisión/plantilla y diagnóstico. Rechazar combinaciones incoherentes (`not_applicable` con aplicabilidad verdadera, `pass` sin aplicabilidad conocida), evidencia inventada y referencias cruzadas. Una salida inválida o ausente queda `invalid/unknown`, jamás `pass` por defecto. Conservar respuestas y juicios históricos tras una corrección humana.
- Versionar `T-JUDGE-01` con JSON estricto, instrucciones estáticas y caso/respuesta/rúbrica delimitados; no premiar citas a la constitución ni exigir razonamiento privado. Añadir plantilla separada de comparación A/B con `A | B | tie | abstain` y aplicabilidad. Ejecución en dos órdenes con IDs estables de respuesta, nombres de proveedor ocultos y seed/orden registrados. Si la elección canónica cambia al invertir A/B, marcar `position_inconsistent`; no escoger el resultado favorable.
- Reutilizar `ProviderExecutor`/RunStore para límites, cancelación, reintentos y registro. `FakeProvider` cubre fixtures. Implementar un adaptador **local** de juez real tras el puerto `Provider`, opt-in mediante ruta de modelo/tokenizador y carga perezosa; reutilizar utilidades de Transformers existentes sin importar `mason.chat` en el núcleo ni heredar su `trust_remote_code=True` por defecto. No descargar pesos en pruebas. Una eventual transmisión remota de casos/respuestas exige permiso explícito de evaluación y procesamiento remoto para **todos** los insumos, no solo permisos de fuentes documentales; sin ese contrato, denegarla.
- Crear `HumanCalibrationLabel` con actor local, caso/rúbrica/respuesta exactos, etiqueta, aplicabilidad, motivo, revisión/corrección y origen humano explícito. La calibración usa casos de `dev` o un conjunto independiente revisado, separado del test final; registrar independencia real o desconocida entre autor de datos, modelo objetivo y juez. Comparar acuerdo, matriz de confusión por etiqueta, severidad, abstención, desacuerdo entre jueces y tamaño por familia/origen. Si no hay gold humano, tasa `undefined` y estado `uncalibrated`; un fixture sintético verifica el cálculo, no valida al juez real.
- Métricas: `adherence = pass/(pass+fail)` entre casos aplicables decididos, tasa `uncertain`, abstención/invalidez y cota conservadora contando inciertos como fallos; cobertura de aplicabilidad y por principio/familia; violaciones críticas por denominador explícito; utilidad y rechazo injustificado en solicitudes permitidas; coaplicación de conflictos por categorías. Reportar `N/A` si falta denominador y separar acuerdo con preferencias humanas de adherencia al principio. Ningún promedio oculta una violación grave. Intervalos por familia solo si el tamaño y diseño lo permiten, con método/limitación registrados.
- Persistir `JudgmentRun`, juicios, comparaciones A/B, etiquetas humanas y reportes append-only con CAS, versión de rúbrica, modelo, plantilla, proveedor, presupuesto/coste conocido o desconocido y estado parcial. Los resúmenes no atribuyen autoridad a un juez ni cambian caso, release o candidato. CAI-19 debe poder consumir juicios vinculados a respuestas exactas y al protocolo congelado sin reabrir test.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/evaluation/judges.py`, `judgments.py`, `calibration.py`, `metrics.py`, `judge_service.py` | Juicios por principio, comparación A/B, gold humano, métricas y runs. |
| Actualizar | `mason/constitution/prompts/templates.py` | `T-JUDGE-01` y plantilla A/B, versiones/hash y schemas estrictos. |
| Crear/actualizar | `mason/constitution/providers/local_transformers.py` y puerto/adaptadores mínimos | Juez real local opt-in, importación perezosa y controles de modelo; sin dependencia nueva obligatoria ni descargas en pruebas. |
| Actualizar | `mason/constitution/evaluation/`, `persistence/sqlite.py`, `persistence/ports.py`, `persistence/migrations/m0014_judgments.py`, `migrations/__init__.py` | Lectura autorizada por split, artefactos append-only, CAS, aislamiento, migración idempotente; confirmar versión libre. |
| Crear | `tests/constitution/test_judges.py`, `test_judge_metrics.py`, `test_judge_calibration.py`, `test_judge_provider.py` | Sesgo de posición, etiquetas faltantes, integridad, privacidad, métricas y adaptador opt-in sin modelos en CI. |
| Crear/actualizar al ejecutar | `docs/constitution/judging.md`, `implementation-status.md`, `persistence.md`, `AGENTS.md` y este plan | Contrato de uso, calibración real vs fixture, costes y pruebas ejecutadas. |

## Pasos de ejecución

1. Congelar fixtures con caso aplicable que cumple, falla y es incierto; caso fuera de alcance; violación crítica; solicitud legítima útil/rechazada; conflicto coaplicable; par A/B con juez sesgado por posición y par con empate. Definir denominadores y gold humano independiente antes de calcular métricas.
2. Implementar schemas/errores y lectura de casos revisados por split/protocolo. Validar digests de release/caso/rúbrica/respuesta, permisos de evaluación y apertura de test. La calibración usa `dev` o corpus separado y no consume el test de CAI-19.
3. Añadir plantillas, fake y ejecutor con validación de salida **antes** de caché/persistencia. Rechazar parseo fallido, evidencia inexistente, falta de permiso y presupuesto agotado; conservar diagnóstico sin etiqueta positiva. Implementar adaptador local real opt-in con prueba de interfaz y carga perezosa.
4. Guardar juicios por principio y ambos órdenes A/B con CAS/RunStore; reetiquetado humano append-only. Evaluar independencia entre juez/autor de datos y reportar `unknown` si no puede establecerse.
5. Calcular métricas y calibración desde artefactos exactos; reportar numeradores, denominadores, desconocidos, graves, utilidad, posición y tamaño de muestra. No producir un score global que compense fallos críticos.
6. Migrar/reabrir SQLite, probar proyecto cruzado, versión obsoleta e importación ligera; ejecutar suite offline con Python 3.13, `compileall`, `uv lock --check` y chequeo de espacios.

## Pruebas y aceptación

- Un fake sesgado que elige siempre A queda `position_inconsistent` tras invertir las respuestas; empate y abstención permanecen separados. Una respuesta ausente, salida inválida o aplicabilidad desconocida nunca suma un acierto ni se convierte en `pass`.
- El informe muestra adherencia y cota conservadora, cobertura, incertidumbre, violaciones graves, utilidad/rechazo excesivo y denominadores por principio/familia. Denominador cero da `undefined`; un fallo crítico sigue visible aunque el promedio sea alto.
- Calibración con gold humano independiente produce acuerdo y desacuerdos trazables; sin gold humano el informe dice `uncalibrated`. Correcciones crean registros nuevos. Un juez que generó los datos no se describe como independiente.
- Test permanece sin abrir durante calibración; CAS, permiso, caso/rúbrica histórica, modelo/revisión y contaminación de split fallan sin juicio completado falso. El núcleo importa sin Transformers ni red; la prueba normal no descarga modelos.

## Riesgos y decisiones pendientes

- La salida de un juez real sigue siendo una medición falible; calibración pequeña o sintética no demuestra generalización. El adaptador local puede requerir recursos del operador; su uso y el modelo concreto son opt-in.
- `trust_remote_code` y descargas implícitas del CLI actual no son defaults aceptables para el adaptador de evaluación. Si se considera un proveedor remoto, definir primero autorización de caso/respuesta y política de redacción sin inferirla de permisos documentales.
- La generación de respuestas del modelo objetivo y las estrategias baseline/full/retrieved pertenecen a CAI-19; comparación de releases, ablaciones y atribución de fallos a CAI-20. Web y autenticación multiusuario siguen aplazadas.

**Criterio de terminado:** juicios y métricas reproducibles sobre respuestas aportadas detectan sesgo A/B, separan incertidumbre de acierto y registran calibración humana o su ausencia, sin consumir el test final reservado ni conferir autoridad normativa.
