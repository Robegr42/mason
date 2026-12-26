# CAI-16 — Aprendizaje activo y deliberación local opcional

**Estado:** implementado offline; contrato y límites en `docs/constitution/active-learning.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §8.2–8.4, §9.4, §11.4 y §17 (CAI-16).

**Dependencias:** CAI-15 para hipótesis GCAI, desacuerdos y comparación; CAI-14 para incertidumbre/cobertura de reconstrucción; CAI-13 para pares, consentimientos y splits; CAI-09/10 para conflictos, revisión y linaje. CAI-15 debe implementarse y verificarse antes de ejecutar este plan. CAI-13/14 aún no tenían commit al redactarlo. CAI-25 conserva web, autenticación multiusuario y deliberación colectiva real; el usuario los pospuso.

## Objetivo y punto de partida

Elegir preguntas útiles para revisión humana desde un pool finito, con prioridad **explicable**, diversidad y presupuesto; registrar una muestra aleatoria de control para comparar la selección. Usar, cuando el operador lo habilite, aportaciones locales de varios actores declarados para mostrar acuerdo y desacuerdo sin convertir votos en autoridad normativa.

`ReviewTask` de CAI-10 ya ofrece prioridad 0–100, cola con CAS, `claim/defer/resume`, razones, política y eventos; no hay ronda de muestreo ni criterio de reingreso tras diferir. CAI-13/14 tienen splits y métricas, pero la lectura directa de test por actor local autorizado sigue siendo posible; el selector de CAI-16 debe consumir únicamente vistas de exploración `train/dev` y artefactos permitidos. `GapSuggestion`, `ConflictRecord`, `EvidenceAssessment` y las incertidumbres ICAI/GCAI son señales de entrada, no decisiones automáticas.

## Impacto arquitectónico y contratos

- Definir `ActiveInquiry` inmutable con proyecto, pregunta/alternativas, tipo (`preference`, `reason`, `value`, `evidence`, `conflict`, `scope` u otro conjunto versionado), objetivo y digest exactos, familias/ámbito, señales disponibles, origen y finalidad. La pregunta no copia texto privado en un manifiesto público. Un pool versionado registra IDs, digests y elegibilidad; filtra consentimientos retirados, objetivos históricos y cualquier ítem de test o evaluación independiente. Un score faltante es `unknown`, no cero simulado.
- Fijar política inicial determinista y auditable: estratos por tipo, severidad, incertidumbre, bajo soporte, cobertura, desacuerdo y abstención; desempate estable por seed/digest, topes por familia/actor/tema y protección de conflictos críticos y perspectivas minoritarias. Guardar componentes y explicación de cada prioridad, descartes y alternativas. Un ranking ponderado configurable puede ser posterior, pero no depender de un único score LLM ni fingir señales de jueces aún no implementados.
- Registrar `SelectionRound` append-only con pool y digests, política/versión, seed, cuota priorizada, **cuota aleatoria reservada antes de ver respuestas**, presupuesto total/por estrato, límites de rondas y criterio de parada. Los brazos prioritario/control se eligen sin solaparse y con la misma elegibilidad. Conservar los no elegidos y el motivo; no reordenar retroactivamente una ronda cuando entren datos nuevos. La evaluación independiente/test queda fuera del pool y de cualquier ajuste posterior.
- Reutilizar la cola CAI-10: una pregunta seleccionada se convierte en `ReviewTask` de tipo `active_inquiry` con digest/permiso verificados. Extender la resolución de objetivos y la matriz de permisos de gobernanza para ese tipo, sin crear otra cola. `claim/defer/resume` conservan CAS y actor; registrar respuesta enlazada a `PreferenceAnnotation` (CAI-13), `StatementInput`/objeción o `CaseDecision` según el tipo. Cerrar una pregunta solo con respuesta válida o decisión explícita, sin aprobación por silencio; si el registro de respuesta y cierre no es atómico, hacer el cierre idempotente y recuperable.
- Una pregunta diferida no reaparece automáticamente en otra ronda con la misma huella de `(objetivo, digest, evidencia, política, permiso)`. Solo una nueva evidencia material o una decisión humana explícita permite revisitarla, con evento que referencia el diferimiento anterior y explica el cambio. Una respuesta/corrección conserva el historial append-only; si cambia la fuente/consentimiento, la tarea queda histórica.
- Aplicar límites duros antes de encolar o invocar proveedores: máximo de preguntas, revisiones por ronda, cuota por actor/grupo, tiempo y coste cuando se conozcan. `RunStore` o un manifiesto de ronda registra consumo real y agotamiento; duración humana desconocida queda desconocida. Terminación explícita por pool agotado, presupuesto, falta de evidencia nueva o cancelación. Ningún bucle autónomo genera preguntas ilimitadas.
- **Deliberación local opcional**, desactivada por defecto: reunir varias anotaciones o aportaciones consentidas sobre el mismo objetivo usando actor seudónimo y origen humano/IA/fixture separados; conservar abstenciones, objeciones, alternativas y diferencias por grupo definido y consentido. Vincular cualquier reformulación a `EditorialTransformation` y remitir conflictos a CAI-09/10. Reportar distribución, acuerdo/disenso y cobertura con numerador/denominador; no inferir rasgos sensibles, consenso poblacional, quorum ni legitimidad a partir de conteos. Identidades locales no son autenticación.
- Comparar rendimiento de selección priorizada y control aleatorio con el **mismo presupuesto humano declarado**: preguntas respondidas, incertidumbre o vacío resuelto bajo criterio revisado, esfuerzo registrado si existe y distribución por estrato. Distinguir análisis exploratorio de test confirmatorio y advertir sesgo de selección/tamaño pequeño. El selector no ratifica candidatos, conflictos ni releases.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/active_learning/models.py`, `pool.py`, `ranking.py`, `rounds.py`, `service.py` | Preguntas, señales, estratos, selección priorizada/control, presupuestos y reingreso tras diferimiento. |
| Actualizar | `mason/constitution/governance/models.py`, `store.py`, `cli.py` y adaptadores pertinentes | Objetivo `active_inquiry`, permisos de política, transición y consulta dentro de la cola existente; comandos locales sin decisiones por defecto. |
| Integrar | `mason/constitution/preferences/`, `icai/`, `gcai/`, `conflicts/`, `extraction/` mediante puertos de lectura | Elegibilidad y señales con digests, sin introducir test ni leer contenido sin permiso. |
| Crear/actualizar | `mason/constitution/persistence/migrations/m0012_active_learning.py`, `migrations/__init__.py`, `sqlite.py`, `ports.py` | Rondas/preguntas/eventos append-only, CAS, consulta, recuperación e integridad; confirmar número físico al implementar. |
| Crear | `tests/constitution/test_active_learning.py`, `test_active_learning_queue.py`, `test_active_learning_deliberation.py` | Ranking, control aleatorio, presupuesto, diferidos, privacidad, migración y modo colectivo local. |
| Crear/actualizar al ejecutar | `docs/constitution/active-learning.md`, `implementation-status.md`, `governance.md`, `persistence.md`, `AGENTS.md` y este plan | Contrato, métricas, sesgos, límites y verificación real. |

## Pasos de ejecución

1. Congelar fixture con alto desacuerdo, conflicto crítico, fuente insuficiente, caso de abstención, principio raro, duplicados de familia, pregunta diferida y pool de evaluación excluido. Definir política/seed y resultados esperados antes de implementar el ranking.
2. Construir lectores de señales por proyecto/digest/split y verificar vigencia, permisos y origen. Una señal ausente queda `unknown`; ningún dato de test, texto privado o grupo no consentido llega al pool, puntaje, logs o prompts.
3. Implementar política determinista con diversidad y presupuestos. Reservar muestra aleatoria de control primero, congelar ronda y explicaciones, luego encolar tareas CAI-10 con CAS. Fallos de encolado no duplican preguntas ni cambian el manifiesto histórico.
4. Enlazar respuestas/abstenciones/diferimientos a artefactos CAI-13/10 con referencias exactas. Recuperar tras interrupción y exigir evidencia nueva o revisión humana para reabrir un diferido; registrar el motivo y la huella anterior.
5. Añadir modo local de múltiples aportaciones solo si se habilita: desacuerdo y minoría permanecen visibles según permiso, reformulaciones tienen linaje editorial y ninguna agregación cambia autoridad. Verificar que un fixture IA no cuente como participación humana.
6. Comparar selección priorizada/control bajo presupuesto igual, reportar denominadores, datos faltantes, distribución y límites de representatividad. Ejecutar migración/reapertura, suite offline Python 3.13, `compileall`, `uv lock --check` y chequeo de espacios.

## Pruebas y aceptación

- Mismo pool/política/seed produce idéntica ronda, prioridades y explicaciones; cambiar evidencia, consentimiento, política o seed cambia el digest pertinente. Conflictos críticos, casos raros y estratos tienen protección explícita; duplicados no monopolizan la cola.
- Cuotas y límite de rondas se cumplen, el control aleatorio es reproducible y no se solapa con el brazo priorizado. El reporte compara ambos con denominadores y presupuesto humano igual; test independiente no participa en selección ni ajuste.
- Una tarea diferida con huella intacta no se reencola; evidencia material nueva o decisión humana explícita permite una nueva tarea enlazada. CAS obsoleto, objetivo histórico, actor sin permiso, respuesta inválida y reinicio no crean decisiones ni eventos parciales falsos.
- El modo local opcional conserva votos, razones, abstenciones, objeciones y minorías con linaje y privacidad. Nunca ratifica, presume representatividad ni simula multiusuario; las pruebas usan personas sintéticas etiquetadas como fixture.

## Riesgos y decisiones pendientes

- La prioridad explica por qué se preguntó; no prueba que la respuesta sea más verdadera o socialmente representativa. El control aleatorio y la evaluación independiente ayudan a detectar sesgo, pero muestras pequeñas no permiten estimar impacto general.
- Algunos insumos previstos por el spec (discrepancias entre jueces/modelos reales) todavía no existen; marcarlos como no disponibles, sin bloquear las señales implementadas ni fabricar scores. CAI-18 añadirá evaluación conductual y CAI-25 la infraestructura multiusuario si el mantenedor la solicita.
- La cola local usa actor seleccionado y SQLite sin autenticación fuerte; la deliberación opcional es un registro local auditable, no participación colectiva verificada. No crear web, servicio remoto ni permisos implícitos.

**Criterio de terminado:** una ronda finita y reproducible prioriza preguntas con razones y presupuesto explícitos, reserva control aleatorio, respeta diferimientos y splits, y conserva desacuerdo local sin conceder autoridad normativa.
