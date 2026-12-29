# CAI-24 — Núcleo general, overlays de dominio y varios idiomas

**Estado:** implementada con límites en el worktree `feat/cai-24` (migración `0019`). Detalle, contratos y límites en `docs/constitution/modules.md`.

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §2.1, §3, §7.2–7.4, §10–12 y §17 (CAI-24). **Dependencias funcionales:** releases CAI-12 y evaluación comparativa CAI-20. CAI-23 puede aportar análisis formal opcional, pero no es requisito.

## Objetivo y punto de partida

Componer un núcleo constitucional general con módulos de dominio sin transferir autoridad, excepciones o permisos de forma implícita. Añadir formulaciones por idioma y pruebas de aplicación para que un proyecto general pueda incorporar reglas especializadas de forma deliberada y verificable.

`Scope` 1.0 declara perfiles y dominios, no idioma; `ConstitutionRelease` conserva un snapshot ratificado inmutable y `compile_prompt` selecciona revisiones de una release. No hay un contrato de módulo/overlay ni equivalencia multilingüe aprobada. CAI-09 detecta tensiones provisionalmente y CAI-10/12 reservan resolución y ratificación a personas autorizadas. Las fuentes no se traducen automáticamente para crear nuevas normas.

## Impacto arquitectónico y contratos

- Definir `ModuleManifest` versionado con tipo `core`/`overlay`, proyecto, release y digest, perfil/dominio, autoridad/política, fuentes/permisos, revisiones incluidas y dependencias. Componer por referencias y generar una **vista candidata** determinista con mapping revision→módulo; una vista no es release ratificada ni concede autoridad al overlay.
- Declarar reglas de aplicabilidad entre módulos: precedencias y excepciones solo cuando la política y una decisión revisada las autorizan para el ámbito combinado. Detectar IDs colisionados, dependencias ausentes, condiciones incompatibles y conflictos CAI-09; dejar resultado `requires_review` si el alcance o autoridad no se pueden resolver. Una excepción de un dominio no se aplica al núcleo ni a otro dominio por mera similitud textual.
- Cuando se necesite autoridad normativa del conjunto, crear un borrador nuevo con linaje a cada release/módulo y pasar por síntesis, validación y ratificación CAI-10/12. Las releases originales y sus digests permanecen inmutables; la compilación experimental de una vista no se publica como release.
- Versionar `LanguageVariant` por identidad/revisión de principio: idioma, texto, responsable, origen, alcance, estado de equivalencia `reviewed`/`uncertain`, digest y enlaces a original. No normalizar Unicode ni inferir equivalencia por traducción automática. Un idioma faltante da fallback explícito a una formulación aprobada permitida por política o error; no fabricar una norma traducida.
- Compilar y evaluar base, overlay y composición con presupuesto y modelo controlados CAI-19/20. Añadir casos base, de dominio, excepciones y formulación multilingüe; reportar cobertura, fallos graves, utilidad, costes y diferencias por idioma. Sin gold humano por idioma, estado provisional.

## Operaciones de archivos previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/modules/{models,composition,language}.py` | Manifests, vista candidata y variantes idiomáticas con linaje. |
| Actualizar | `mason/constitution/graph/`, `conflicts/`, `governance/`, `synthesis/` | Análisis de conflictos, revisión y nuevo borrador cuando haya autoridad combinada. |
| Actualizar | `mason/constitution/inference/{selection,compiler}.py` | Proyección por módulo/idioma y budget sin alterar el IR ni los prompts históricos. |
| Crear/actualizar | Migración `0019` y `persistence/modules.py` | `module_artifacts` append-only, CAS por proyecto, aislamiento, `subject_id`, digest de estado y verificación de histórico de migraciones. |
| Crear | `tests/constitution/test_{module_composition,language_variants}.py` | Núcleo+dominio, conflictos, excepciones y fallback explícito. |
| Crear/actualizar al ejecutar | `docs/constitution/modules.md`, `implementation-status.md`, `AGENTS.md` y este plan | Semántica de composición, permisos, idiomas y límites. |

## Pasos de ejecución

1. Preparar fixture con núcleo general y overlay de dominio ratificados por separado, una norma local compatible, una tensión, una excepción cuyo ámbito no debe filtrarse y variantes en dos idiomas. Congelar la política de autoridad antes de componer.
2. Definir schema estricto y vista de composición pura; validar project IDs, digests, permisos, linaje, dependencias y colisiones. No escribir sobre release alguna.
3. Ejecutar análisis de conflictos y revisión; crear borrador ratificable solo tras decisión explícita. Probar que la vista no se puede exportar ni activar como release por accidente.
4. Registrar variantes idiomáticas revisadas y selección/fallback; probar Unicode, traducción discrepante, idioma ausente y cambio de revisión que invalida la variante anterior.
5. Comparar base/overlay/composición en casos de ambos ámbitos e idiomas con protocolo CAI-20 congelado. Documentar cobertura desconocida y límites de equivalencia humana.
6. Ejecutar suite offline Python 3.13, `compileall`, `uv lock --check --offline` y chequeo de espacios; no añadir traducción remota obligatoria.

## Pruebas y aceptación

- El núcleo funciona solo; añadir overlay no altera sus bytes ni autoridad. Una excepción del overlay queda en su ámbito, y conflicto/precedencia incierta exige revisión.
- Una composición ratificada crea release nueva con linaje completo; vista experimental, traducción pendiente y fuente no autorizada no se publican como normativa.
- Compilación y casos base/específicos conservan restricciones y excepciones al cambiar idioma o dominio; fallback y ausencia de formulación son visibles.
- Comparación reporta resultados por idioma y módulo con denominadores, sin atribuir mejora universal a un fixture sintético.

## Riesgos y decisiones pendientes

- La composición puede alterar autoridad y significado; las decisiones de política deben preceder a la ratificación conjunta.
- La equivalencia entre idiomas exige revisión humana competente y evaluación separada; variantes generadas automáticamente son propuestas, no texto normativo aprobado.
- No fijar dominios ni idiomas obligatorios para Mason; elegirlos cuando exista un caso de uso concreto.

**Criterio de terminado:** módulos y variantes versionados, composición trazable y revisable, nueva ratificación cuando corresponda y evaluación que detecte filtración de ámbitos/excepciones.


## Estado de ejecución en este worktree

- Implementados: manifiestos `core`/`overlay`, política de composición congelada, reglas `precedence`/`exception_scope` revisadas por decisión humana, vista candidata determinista con hallazgos de colisiones/dependencias/condiciones/ámbito/conflictos CAI-09, revisión y autorización explícitas, borrador síntesis CAI-11 enlazado y release CAI-12 con `module_lineage`, variantes por idioma con revisión/fallback/error e invalidación por cambio de revisión, proyección opcional en compilación CAI-19 y evaluación provisional CAI-19/20 por módulo e idioma.
- Ver `docs/constitution/modules.md` para semántica y límites.
- Migración: `0019` sigue a `0017` (CAI-21) y `0018` (CAI-23) en `main`. `apply_migrations` falla cerrado si detecta historia intermedia ausente; las pruebas de integración cubren las actualizaciones de bases de prueba en versiones 17 y 18.
- Límites abiertos: sin traducción remota, sin normalización Unicode, sin gold humano por idioma, evaluación sintética provisional y autoridad normativa solo por revisión/ratificación humana explícita.
