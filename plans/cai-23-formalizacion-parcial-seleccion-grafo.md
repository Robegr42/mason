# CAI-23 — Formalización parcial, testigos y selección por grafo

**Estado:** implementación verificada offline; extensión opcional. No bloquea el harness CAI-20 ni el puente CAI-22. El lenguaje implementado y sus límites se describen en `docs/constitution/formalization.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §2 (P2T/WIRE/C3AI), §7.1–7.4, §11.5–11.8 y §17 (CAI-23). **Dependencias funcionales:** conflictos/testigos CAI-09 y evaluación/ablaciones CAI-20. Confirmar su estado final antes de iniciar.

## Objetivo y punto de partida

Permitir que una persona formalice un subconjunto acotado de reglas/condiciones y compruebe satisfacibilidad de **esa codificación**, con casos testigo y trazabilidad al texto aprobado. Añadir selección de principios asistida por grafo, evaluada contra la selección léxica/full y protegida frente a la pérdida de restricciones vinculantes.

El IR guarda lenguaje natural, ámbito, condiciones, excepciones y relaciones; CAI-08/09 proporcionan grafo, análisis provisional y testigos; CAI-19 selecciona principios para prompts y CAI-20 compara ablaciones. Ninguno prueba automáticamente que toda la constitución sea lógicamente consistente. No hay solver como dependencia aprobada y los resultados de tests sintéticos no calibran equivalencia semántica.

## Impacto arquitectónico y contratos

- Introducir `FormalizationRecord` inmutable por revisión exacta, con texto/digest, ámbito, condiciones, excepciones, predicados permitidos, fórmula acotada, versión del lenguaje y mapeo fórmula→segmentos de regla. Requerir revisión humana de fidelidad antes de usarla en análisis; una edición o nueva revisión vuelve histórica la formalización. Guardar dudas y `not_formalized` explícitos.
- Ejecutar un evaluador local acotado para un subconjunto finito claramente documentado, o un puerto `Solver` con adaptador opcional si se aprueba dependencia. Respuestas `sat`, `unsat`, `unknown`, `not_formalized` incluyen límites de tiempo/tamaño, configuración, modelo/solver y testigo o núcleo insatisfacible verificable cuando exista. `unsat` se refiere a las fórmulas codificadas, no demuestra contradicción de la prosa; `sat` no demuestra ausencia global de conflictos. Timeout o predicado fuera de lenguaje produce `unknown`, nunca `sat` por defecto.
- Vincular resultados a `ConflictAnalysis`, `WitnessRecord` y casos CAI-09/10 sin confirmar conflictos ni modificar autoridad automáticamente. Un testigo guarda hipótesis coaplicables, revisiones y condiciones exactas, validez verificada y resultado humano. Una traducción fallida queda diagnosticada, no corregida por un LLM con fuerza normativa.
- Construir una proyección grafo principio×caso sobre datos `train/dev` autorizados: aplicabilidad, cobertura, coaplicación, redundancia y medidas separadas de preferencia humana/adherencia del modelo. `GraphSelectionPolicy` versionada propone conjuntos y explica omisiones. Restricciones duras, precedencias y excepciones aplicables son obligatorias; ni score bajo ni voto mayoritario las eliminan. La selección es candidata revisable, no una nueva release.
- Evaluar `full`, selección léxica CAI-19 y propuesta por grafo con el mismo modelo, casos, presupuesto y seeds cuando se reclame comparación controlada. Congelar selección antes de test y usar el gate único de CAI-20; reportar ablaciones y violaciones raras, utilidad, incertidumbre, coste y cobertura. No ajustar tras observar test ni presentar mejora en fixture como resultado empírico.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/formalization/{models,validation,solver,service}.py` | Lenguaje acotado, revisión, resultados y testigos. |
| Crear/actualizar | `mason/constitution/graph/selection.py`, `mason/constitution/inference/selection.py` | Proyección de cobertura y política de selección revisable; conservar cierre obligatorio. |
| Actualizar | `mason/constitution/conflicts/`, `governance/` | Enlaces a análisis/testigos y revisión humana, sin autoridad automática. |
| Crear/actualizar | Siguiente migración SQLite, registro y digest de estado | Artefactos append-only, CAS, proyecto y consultas; no reservar número hasta conocer el orden real de CAI-22. |
| Crear | `tests/constitution/test_formalization.py`, `test_graph_selection.py` | Sat/unsat/unknown, fidelidad, límites y normas protegidas. |
| Crear/actualizar al ejecutar | `docs/constitution/formalization.md`, `implementation-status.md`, `AGENTS.md` y este plan | Alcance lógico real, ejemplos, pruebas y límites. |

## Pasos de ejecución

1. Elegir y documentar un lenguaje mínimo con dominios finitos y reglas revisables; congelar fixtures con una codificación fiel, una ambigua, una contradicción bajo hipótesis y un timeout. Si una dependencia de solver externo fuese necesaria, decidirla explícitamente antes de cambiar `pyproject.toml`/lock.
2. Implementar modelos y validador de linaje. Exigir revisión CAI-10 de la traducción exacta y rechazar referencias históricas, predicados desconocidos o cambios en excepciones.
3. Implementar el evaluador/puerto con límites y resultados tipados; guardar testigos y pruebas de round-trip, CAS, corrupción, proyecto cruzado y migración repetida. No elevar un resultado del solver a decisión normativa.
4. Derivar la matriz de cobertura en `train/dev`, proponer selección por grafo y comprobar cierre de dependencias, restricciones duras y excepciones antes de compilar. Registrar revisiones omitidas y razón.
5. Comparar bajo protocolo CAI-20 congelado, con test sintético independiente solo después de seleccionar en dev. Documentar N, incertidumbre, fallos raros y diferencias de longitud/contexto.
6. Ejecutar suite offline Python 3.13, `compileall`, `uv lock --check --offline` y chequeo de espacios. No descargar modelos ni introducir solver obligatorio.

## Pruebas y aceptación

- Fixtures reproducen `sat`, `unsat`, `unknown` y `not_formalized`; un timeout o fórmula fuera de subset no produce una afirmación de consistencia. Testigos muestran las hipótesis exactas.
- Una formalización sin revisión o desfasada no alimenta conflicto ni selección; un resultado válido tampoco ratifica resolución.
- Selección por grafo conserva toda restricción vinculante y sus excepciones aplicables; baja frecuencia o menor score no las borra. La ablación revela pérdida de cobertura sin alterar la release.
- Comparación con selección léxica/full distingue preferencia humana de adherencia y no reutiliza test para ajustar la política.

## Riesgos y decisiones pendientes

- Formalizar prosa puede cambiar su sentido. Mantener texto natural como fuente normativa y el subconjunto lógico como ayuda revisada; no usar `unknown` como permiso.
- Un solver externo, embeddings y umbrales requieren justificación, compatibilidad Python 3.13 y evaluación por idioma/dominio. El baseline sin nuevas dependencias debe seguir importable.
- C3AI puede optimizar una métrica y empeorar otra; no retirar normas protegidas ni inferir causalidad de proyectos o muestras pequeñas.

**Criterio de terminado:** formalizaciones revisadas y acotadas con resultados honestos y testigos trazables; selección por grafo comparada sin pérdida silenciosa de normas vinculantes.


**Verificación de implementación:** antes de renumerar, suite offline Python 3.13 con `ResourceWarning` como error: 392 pruebas aprobadas; tras renumerar, 29 pruebas focalizadas aprobadas juntas, incluida la prueba adicional del enlace entre formalizaciones y testigo CAI-09. No se repitió la suite completa tras la renumeración. Los resultados sintéticos verifican contratos, no eficacia ni fidelidad semántica real.


**Integración:** CAI-21 ocupa `0017` y CAI-23 ocupa `0018` en `main`. El migrador registra ambas en orden. Las bases creadas por el worktree aislado que omitió `0017` requieren reparación explícita y son rechazadas por la guardia de historia.
