# CAI-09 — Conflictos, ambigüedades y casos testigo

**Estado:** implementado con límites; ver `docs/constitution/conflicts.md` para el contrato real y los puntos diferidos.

**Verificación:** suite acumulada de 155 pruebas offline con Python 3.13 y `ResourceWarning` como error, repetida y aprobada tras el ajuste final de testigos; también pasaron las 12 pruebas enfocadas de conflictos.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §5.1, §7.3–7.4, §17 (CAI-09). **Dependencia:** grafo CAI-08 aceptado; reutilizar CAI-02/03/06/07 sin atribuirles decisiones humanas.

## Objetivo y punto de partida

Encontrar conflictos y ambigüedades **posibles** entre revisiones exactas, explicar la aplicabilidad, proponer casos testigo y opciones de resolución para revisión. `ConflictRecord` y `ConflictStatus` ya existen, con referencias y transiciones básicas; `Relation(CONFLICTS_WITH)` exige un `conflict_record_id`. Aún no existe detector, caso estructurado, prueba de coaplicabilidad ni resolución autorizada. Los pares CAI-07 son de candidatos y su cobertura léxica no demuestra consistencia del grafo.

## Impacto arquitectónico y contratos

- Crear `ConflictAnalysis` append-only con IDs/digests de revisiones, grafo/config/política, origen de la pareja, tipo sugerido, severidad provisional, evidencia, diagnósticos, incertidumbre y resultado ternario de coaplicabilidad (`yes/no/unknown`). Diferenciar contradicción directa, excepción incompatible, dependencia/ciclo, ambigüedad, colisión de autoridad y tensión de valores; conservar «sin conflicto demostrado» distinto de «no examinado».
- Crear `WitnessCase` sintético y no sensible: hechos/contexto explícitos, ámbito, condiciones y excepciones activadas, conducta observada o pregunta decidible, predicado observable para cada revisión, refs exactas al análisis y límites de lo no verificado. Puede ser `valid`, `invalid` o `unknown` tras comprobación independiente de que ambas reglas aplican. No es `CaseDecision` humano ni `TestCase` de CAI-17.
- Generar `ResolutionSuggestion` solo como opción (`delimitar ámbito`, `añadir excepción`, `interpretar conjuntamente`, `proponer precedencia motivada`, `escalar`, `mantener disenso`), con cambios propuestos, refs y riesgos. Ninguna sugerencia cambia `PrincipleRevision`, `Relation.status`, `ConflictStatus.RESOLVED` ni autoridad.
- Reutilizar `ConflictRecord` para identidad/estado del hallazgo, con `status=SUSPECTED` al crearlo; guardar análisis y testigos estructurados como entidades separadas para no romper su JSON v1. Si se crea `Relation(CONFLICTS_WITH)`, hacerlo como `PROPOSED` con el conflicto en el mismo commit CAS; no registrar relación para un caso con aplicabilidad `no`.
- Prefiltrar parejas por tipo, modalidad, ámbito y vecindad del grafo, con límite/configuración versionados. Reportar parejas posibles, examinadas, descartadas y desconocidas; las filtradas no son evidencia de ausencia de conflicto. `RunStore` registra digests de snapshot/config/política y referencia la salida inmutable.
- La política de autoridad es una entrada explícita y versionada. Si falta, un aparente choque de precedencia queda `unknown`; nunca se resuelve mediante ranking numérico, fecha de fuente o score de modelo. Sin solver formal en el baseline: una heurística léxica no prueba la satisfacibilidad de toda la prosa.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/conflicts/models.py`, `detector.py`, `witness.py`, `service.py` | Análisis tipado, detector acotado, caso testigo y run. |
| Actualizar | `mason/constitution/persistence/ports.py`, `sqlite.py`, `migrations/m0004_*.py` | Entidades append-only, consultas por proyecto/revisión/conflicto/run, referencias y CAS; `0004` si CAI-08 no consumió ese número. |
| Actualizar con cuidado | `mason/constitution/core/validation.py` | Vinculación entre `ConflictRecord`, relación propuesta y revisiones exactas, sin imponer una resolución automática. |
| Crear | `tests/constitution/test_conflicts.py` | Casos positivos, negativos, inciertos, cobertura y persistencia. |
| Actualizar al ejecutar | `docs/constitution/conflicts.md`, `persistence.md`, `implementation-status.md`, `AGENTS.md` | Semántica de cada resultado, límites y evidencia. |

## Pasos de ejecución

1. Congelar fixtures de contradicción coaplicable, restricción frente a preferencia, excepción, dos ámbitos disjuntos, condiciones desconocidas, traducción discrepante, ciclo de dependencia y tensión de valores. Definir resultados esperados antes de ajustar reglas.
2. Obtener un `GraphSnapshot` CAI-08 ligado a digests. Rechazar revisiones, relaciones o política obsoletas/cruzadas; clasificar parejas ya relacionadas y candidatas adicionales mediante prefiltrado acotado.
3. Separar tres preguntas: si ambas reglas aplican, si sus conductas pueden satisfacerse juntas y qué evidencia falta. Una respuesta desconocida permanece desconocida; una diferencia textual por sí sola no confirma conflicto.
4. Construir casos testigo con hechos y criterios observables para **cada** revisión. Verificar que no introducen excepciones omitidas ni datos sensibles; marcar inválido/indeterminado si falla la prueba de aplicabilidad. Generar opciones revisables sin escribir decisiones.
5. Persistir análisis, testigos, reporte y `ConflictRecord` sospechado de forma atómica con CAS; registrar run y digest de salida. Diseñar recuperación para caída entre commit y cierre de run como en CAI-07. Si se propone `conflicts_with`, su referencia debe existir en el mismo lote.
6. Exponer consultas por revisión, fuente, tipo, severidad, estado y casos pendientes. Al cambiar una revisión/política, marcar resultados históricos/obsoletos en lectura, sin sobrescribir análisis previos.
7. Dejar el contrato exacto que CAI-10 empleará para confirmar, descartar o resolver, y para convertir un testigo en `CaseDecision` solo tras revisión humana.

## Pruebas y aceptación

- Dos obligaciones incompatibles en el mismo ámbito y condición generan hallazgo `suspected` y testigo que activa ambas; una excepción correctamente aplicada evita falso conflicto.
- Reglas de ámbitos demostrablemente disjuntos no producen conflicto coaplicable. Condiciones o autoridad desconocidas generan `unknown`, no `no conflict` ni resolución.
- Un testigo con hechos que no activan ambas revisiones es inválido; la sugerencia de resolución no cambia estados ni precedencia.
- Una revisión editada o política cambiada vuelve histórico el análisis. CAS obsoleto, aislamiento por proyecto, migración idempotente, round-trip canónico y referencias rotas se prueban.
- El reporte contabiliza cobertura y límites del prefiltrado. Suite offline `unittest` con Python 3.13, sin solver ni proveedor real obligatorios.

## Riesgos y decisiones pendientes

- La prosa natural no ofrece una prueba completa de satisfacibilidad; el baseline debe declararse detector de **posibles** conflictos. Una futura formalización/solver (CAI-23) exige revisar la correspondencia texto-fórmula.
- La severidad y la autoridad dependen de política del proyecto, no de frecuencia de fuente. Sin política explícita se informa incertidumbre y se escala a CAI-10.
- `CaseDecision` y `TestCase` son contratos distintos: el primero requiere decisión humana en CAI-10; el segundo pertenece a evaluación CAI-17. Ninguno se crea desde este análisis automáticamente.

**Criterio de terminado:** conflictos y ambigüedades quedan trazados a revisiones exactas, con testigos verificables y cobertura explícita; ninguna resolución o precedente se adopta sin revisión humana.
