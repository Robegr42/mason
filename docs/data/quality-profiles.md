# CORPUS-20: perfiles, métricas por unidad e idioma local

## Activación y compatibilidad

La sección opcional `data_curation.quality` selecciona una política independiente de `project.profile`, que sigue siendo metadato. Al omitirla, `evaluate_quality`, la configuración efectiva, los reportes, la selección y los digests conservan el contrato previo. Los perfiles opt-in versionados por `quality-profiles-1` son `general`, `literary`, `code`, `technical` y `multilingual`. Ninguno concede permisos, clasifica contenido editorial ni cambia la normalización conservadora.

```yaml
data_curation:
  quality:
    profile: multilingual
    language:
      backend: local_lexicon
      model_path: language.json
      model_sha256: "<sha256 del archivo local>"
      model_version: "mi-lexico-1"
      license_id: "identificador-declarado"
    thresholds:
      - metric: bidi_mark_ratio
        action: review
        at_least: 0.25
```

`thresholds` es opt-in y admite hasta 32 reglas. Cada regla declara métrica, acción (`warning`, `review` o `reject`) y umbral en `(0,1]`. Las métricas admitidas son `private_use_ratio`, `bidi_mark_ratio`, `unassigned_ratio` (denominador: caracteres) y `uncertain_element_ratio` (denominador: hojas). Cada recibo contiene numerador, denominador, unidad, valor o `null` si no aplica, perfil, versión y decisión. `warning` y `review` requieren revisión; `reject` bloquea el gate. Los bloqueadores técnicos heredados, como U+FFFD confirmado, NUL, controles y CID sin resolver, siguen aplicándose. No hay umbrales de calidad literaria, semántica ni `overall_quality`.

`measure_units()` informa por hoja `block_id`, tipo, página, recuentos Unicode, letras, scripts y saltos. Agrega recuentos por página y cantidad de elementos PDF inciertos sin guardar texto. Limita el detalle a 5000 hojas y 1000 páginas; `truncated` indica pérdida de detalle del reporte, mientras los bloqueadores y umbrales documentales usan las métricas completas. Código, ecuaciones, celdas de tabla, versos y tipos desconocidos no se evalúan como prosa. El bloque TXT genérico mantiene su texto intacto.

## Evidencia de idioma

El estado inicial es `und`. Los scripts Unicode no se convierten en etiquetas de idioma. El detector solo recibe hojas elegibles de prosa o `text` genérico (este último queda excluido en perfil `code`), hasta 5000 hojas. `SourceRecord.language` se muestra como declaración separada; una discrepancia detectable requiere revisión y no sobrescribe la declaración. El reporte contiene etiquetas por bloque, estado `detected`/`mixed`/`und`, cobertura, cantidad de tokens, aciertos y `evidence_share`. La confianza calibrada queda `null` para el adaptador local.

`local_lexicon` es un adaptador determinista para un JSON local aportado por el proyecto, no un modelo estadístico ni una estimación de precisión lingüística. La ruta debe estar bajo la raíz autorizada; se leen como máximo 256 KiB, se verifica SHA-256 antes de parsear, no se abre red y no se registran ruta privada ni texto. El JSON tiene `schema_version: "1"` y `languages`, con 2–16 códigos de idioma y listas de 3–2048 tokens discriminativos de 2–32 letras. Un bloque necesita al menos tres tokens distintos de un idioma. Varios idiomas con evidencia suficiente se mantienen como mezcla. Archivo ausente, hash distinto o contenido inválido producen `und` y revisión, nunca descarga ni rechazo automático. `license_id` es una declaración de configuración, no una comprobación legal de los datos del modelo. `FakeDetector` permite probar el puerto sin archivo ni red.

La elección de un detector estadístico como fastText queda abierta hasta revisar licencia de código y pesos, Python 3.13, uso de memoria/CPU y corpus autorizado. El léxico local tiene cobertura limitada y puede abstenerse; sus etiquetas no son gold humano ni activan autorización de entrenamiento.

## Integridad y gates

La política entra en el digest efectivo y los detalles de `QUALITY_*`. `verify_run` compara las métricas por unidad con el snapshot y valida IDs de evidencia lingüística y versión/perfil. El reporte no incluye el texto ni la ruta del modelo. Calidad técnica, idioma, permiso `training`, split y parcialidad siguen siendo decisiones separadas. Una revisión o abstención deja el snapshot fuera de entrenamiento; un rechazo técnico impide seleccionarlo. La calidad de contenido y `overall_quality` permanecen sin calibrar y `null`.
