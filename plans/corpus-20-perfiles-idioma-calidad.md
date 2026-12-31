# CORPUS-20 — Perfiles, idioma y calidad avanzada

**Estado:** perfil técnico opt-in implementado; ver `docs/data/quality-profiles.md`. **Base del plan:** `feat/corpus-pipeline` en `602735f`, más CORPUS-17/18 locales; CORPUS-19 aporta señales de elementos. **Fuentes:** `CORPUS_PIPELINE_SPEC.md` §§8–9.1 y lote 20, `docs/data/normalization-quality.md`, `mason/data/quality/`.

## Objetivo y contratos existentes

Añadir políticas de calidad por perfil, métricas por bloque/página e identificación lingüística local opcional sin penalizar prosa no convencional, código, matemáticas o documentos multilingües. Hoy `project.profile` es un token de metadato, la normalización solo acepta `general_conservative`, `measure_document` agrega caracteres/scripts/cobertura a nivel documento, y `evaluate_quality` deja `content_quality` y puntuaciones globales en `null` por falta de calibración. `SourceRecord.language` es metadato declarado, no una detección verificada. El pipeline ya separa normalización, calidad técnica, permisos y selección de vista.

## Impacto arquitectónico y operaciones previstas

| Operación | Archivos/módulos | Contrato |
|---|---|---|
| Crear | `mason/data/quality/profiles.py` | Perfiles versionados (`general`, `literary`, `code`, `technical`, `multilingual` propuestos) y reglas aplicables por tipo de bloque/finalidad, con umbrales explícitos solo para señales técnicas medibles. Sin heredar permisos desde el perfil. |
| Crear | `mason/data/quality/language.py` | Puerto de detector local y `LanguageAssessment`: idioma(s), `und`, confianza, cobertura y versión/hash de modelo; adaptador falso para pruebas y backend real opt-in con archivo local autorizado. |
| Actualizar | `mason/data/quality/{metrics,service}.py`, `mason/data/normalization/rules.py` | Métricas por hoja/página, denominadores y `null` cuando no aplica; decisiones explicadas por regla/perfil. Mantener protección de `code`, `math`, `equation`, `table`, `verse` y desconocidos. |
| Actualizar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/reports/` | Configuración de calidad separada de `project.profile`, digest efectivo, reportes y `verify_run`. Un backend/modelo ausente o no autorizado produce `und`/diagnóstico, nunca descarga implícita. |
| Revisar | `pyproject.toml`, `uv.lock` solo tras validar adaptador real | Dependencia opcional, versión/licencias de código y pesos, Python 3.13, memoria/tiempo y cargas perezosas; el núcleo sigue importable sin modelo. |
| Crear/actualizar | `tests/data/test_quality_profiles.py`, pruebas de pipeline, `docs/data/quality-profiles.md`, `AGENTS.md` | Fixtures de poemas, código, fórmulas, CJK/RTL/multilingüe, texto corto, metadato de idioma discrepante, ausencia de modelo y gates. |

## Contrato propuesto

1. El comportamiento actual es el perfil predeterminado exacto. No reinterpretar `project.profile` como política ni cambiar decisiones/revisiones históricas al omitir la nueva configuración. El perfil se selecciona explícitamente en `data_curation.quality`; un futuro perfil por fuente deberá venir de configuración confiable, no de texto del documento.
2. Medir por bloque y página: caracteres, categorías/scripts, controles/CID/PUA/U+FFFD, cobertura, señales de layout y elementos inciertos de CORPUS-19. Exponer numerador, denominador, unidad, `not_applicable` y versión de regla. Un bloque matemático no recibe evaluación de prosa; un poema y código mantienen saltos/indentación. Las métricas técnicas nunca se confunden con permiso de uso o calidad editorial.
3. El idioma por defecto es `und` (indeterminado), válido para texto breve, mixto o sin detector. Un detector opt-in recibe solo hojas elegibles, devuelve varias etiquetas cuando hay mezcla y registra confianza/abstención. Scripts Unicode son señales, no etiquetas de idioma. `SourceRecord.language` se muestra como declaración separada y discrepancias son revisables, sin sobrescribirla.
4. El backend real se habilita únicamente con modelo local explícito y hash/versiones registrados, sin descarga ni llamadas de red. Evaluar `fastText` y alternativas frente a licencia del código/modelo, CPU/memoria, Python 3.13 y corpus autorizado antes de elegir. El adaptador falso determinista permite probar contratos sin pesos reales. Ausencia o fallo del backend no rechaza automáticamente el documento.
5. Umbrales configurables de métricas técnicas (`warning`/`review`/`reject`) requieren unidades y perfil; conservar bloqueadores duros actuales. Las dimensiones y puntuaciones no calibradas permanecen `null` o marcadas orientativas y no gobiernan exportación. `overall_quality` solo podrá habilitarse con gold humano, protocolo, versión y calibración aprobados; no aplicar los rangos numéricos ilustrativos de la especificación como estándar.
6. La selección de entrenamiento sigue exigiendo permisos y split; los filtros de privacidad/licencia de CORPUS-23 y descontaminación de CORPUS-24 no se anticipan por una puntuación de calidad. `verify_run` compara política/versiones/digests y reportes sin texto completo ni rutas de modelo privadas.

## Pasos ordenados

1. Congelar fixtures por tipo de bloque y propósito, y documentar las decisiones actuales de `evaluate_quality`; separar métricas técnicas, idioma y aptitud de contenido antes de añadir umbrales.
2. Diseñar perfiles con herencia explícita del conservador y esquema de configuración versionado. Probar que la opción omitida conserva manifest, revisión, reportes y selección vigentes.
3. Implementar métricas por hoja/página con límites de tamaño y cardinalidad; conservar informes resumidos y anclajes a IDs, no texto sensible. Integrar señales estructurales inciertas de CORPUS-19 sin convertirlas en rechazo universal.
4. Implementar puerto lingüístico y fake; evaluar adaptador real y licencia. Si no se aprueba un modelo local, dejar backend `disabled`/`und` plenamente funcional y documentar esa decisión en vez de simular detección.
5. Aplicar políticas de umbral solo a señales técnicas aprobadas, con razón y denominador; mantener `content_quality` abstenida en dimensiones sin gold. Integrar pipeline, snapshots/reportes y `verify_run`.
6. Medir y documentar falsos positivos por perfil/idioma en fixtures autorizados, tiempo/memoria, compatibilidad y límites. Sin calibración humana no afirmar precisión ni puntuación global.

## Pruebas y aceptación

- Poema, código, tabla/ecuación y texto multilingüe no se rechazan por reglas de prosa; saltos y símbolos se conservan. Bloques sin evidencia lingüística obtienen `und`, no un idioma adivinado.
- Idiomas mezclados permanecen separados por bloque cuando el fake entrega dos etiquetas; un modelo ausente o hash no coincidente produce abstención local y no inicia red/descarga. Metadato `language` declarado no se convierte en gold.
- Umbral técnico explícito produce decisión y motivo auditables con numerador/denominador; un perfil no autorizado o cuota inválida falla en configuración. El perfil por defecto conserva resultados existentes.
- `QualityReport`/manifiestos, snapshots, permisos, split, vistas y `verify_run` pasan roundtrip y pruebas de alteración. Suite `tests/data` con Python 3.13, lock offline si cambia dependencia y `git diff --check`.

## Riesgos y decisiones al implementar

- **Modelo y licencias:** elegir detector real solo tras validar distribución del modelo, dependencia y su licencia para el proyecto. No descargar pesos en verificaciones normales ni ponerlos en el repositorio.
- **Calibración:** sin dataset humano autorizado no se aprueban puntuaciones globales ni thresholds de contenido; los umbrales técnicos pueden ser configurables y opt-in con motivos visibles.
- **Granularidad:** perfiles por documento/bloque requerirán metadata confiable y compatibilidad de schema. No reutilizar `project.profile` ni inferir perfil de instrucciones dentro del corpus.

## Resultado del incremento

La política implementada usa perfiles técnicos seleccionados en `data_curation.quality`, métricas acotadas por hoja/página, umbrales de ratios técnicos con numerador y denominador, y un puerto lingüístico con `FakeDetector` y un léxico local suministrado por el proyecto. No se adoptó fastText ni un modelo estadístico: faltan una distribución de pesos aprobada y una evaluación de licencia, coste y precisión. El léxico local registra hash/versiones, se abstiene sin evidencia y no descarga nada. Las puntuaciones globales y de contenido permanecen `null`. La decisión de añadir un detector calibrado queda abierta y requiere corpus autorizado con etiquetas humanas. Ver el contrato exacto en `docs/data/quality-profiles.md`.
