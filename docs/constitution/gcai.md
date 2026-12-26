# GCAI offline desde razones y valores

CAI-15 produce propuestas revisables, no descubre valores reales ni otorga autoridad normativa. La generación utiliza exclusivamente `FakeProvider`, sin caché y sin red. La identidad de los actores y los permisos son locales; no hay autenticación multiusuario ni cifrado de SQLite.

## Entradas y permisos

`gcai.permissions.StatementPermission` y `record_permission` registran eventos append-only por declaración exacta, actor y finalidad (`induction` y/o `evaluation`); solo su autor puede conceder o revocar. La visibilidad y el consentimiento general de `StatementInput` no conceden estas finalidades. Una declaración objetada, revocada o con revisión hija no se usa. La retirada no elimina físicamente datos ya guardados.

`gcai.inputs.freeze_inputs` recibe el digest de un dataset CAI-13 y declaraciones explícitamente seleccionadas. Una declaración vinculada a preferencias hereda su split; un vínculo que cruza splits se rechaza. Una declaración independiente se asigna antes de generar por hash y seed. El manifiesto registra digests, actor, permisos y canal sin guardar el texto original. Los canales admitidos son `value`, `purpose` y `preference`. `read_train_inputs` revalida permisos y vigencia antes de entregar solo razones y declaraciones train.

La vía contextual usa únicamente razones escritas por humanos, conservando el voto exacto y la presentación incluso para `tie`, `abstain` o `both_bad`; no convierte estos casos en objetivos binarios. Cuenta razones ausentes y orígenes no humanos. La vía general admite declaraciones train sin par. Los metadatos y textos de entrada no se deben publicar; el control de identidad es local.

## Generación y materialización

`gcai.generation.generate` utiliza `T-GCAI-01`, `ProviderExecutor` y `RunStore`. Valida las referencias contra la muestra de train y liga cada soporte y contraejemplo a digests exactos. La atribución de la redacción es siempre `generated`, no una cita atribuida al participante. Los fallos no materializan candidatos. La salida y la muestra se persisten con CAS; un cambio concurrente de consentimiento impide guardar el artefacto.

La agrupación es exacta bajo normalización de espacios y mayúsculas, con canal, ámbito, condiciones y excepciones en la clave. Se conservan miembros y perspectivas minoritarias. Las posibles tensiones entre textos distintos del mismo ámbito son pistas amplias para revisión humana, no diagnósticos de contradicción ni resoluciones. Se retienen todas las alternativas GCAI, sin ordenar su legitimidad por frecuencia.

`gcai.candidates.materialize` crea solo candidatos `PROPOSED` desde un protocolo congelado. El canal contextual utiliza `OriginKind.FEEDBACK` con IDs de train; el general utiliza `VALUE_INDUCTION` y un vínculo persistente a declaraciones, sin inventar spans o feedback. El commit exige CAS y valida procedencia y consentimiento; el vínculo y los candidatos se escriben en la misma transacción. `get_candidate_link` vuelve a comprobar la autorización. Toda adopción posterior pasa por la gobernanza existente.

## Comparación

`gcai.comparison.freeze_comparison` congela el experimento ICAI, ambos brazos GCAI disponibles, predictor, baseline, criterios, métricas dev, seed y uso reportado por los runs antes de test. La comparación se etiqueta `end_to_end` porque GCAI recibe razones o declaraciones adicionales; no es una comparación controlada de entradas idénticas. `evaluate_comparison_once` registra una apertura única por protocolo antes de leer test una vez y comparte esa lectura entre todos los brazos. Si la lectura o la evaluación fallan, esa apertura sigue consumida. Una apertura ICAI/GCAI previa detectada para el mismo dataset vuelve el resultado `exploratory`.

El registro no puede detectar una lectura directa de test fuera de los experimentos ICAI/GCAI ni el conocimiento humano previo: el responsable debe tratar esos casos como exploratorios y usar otro test independiente antes de hacer afirmaciones confirmatorias. El predictor es un objeto local con identidad declarada, sin aislamiento de proceso ni garantía criptográfica de su estado. Las métricas incluyen denominadores, abstención e inversión A/B; la fidelidad a razones y declaraciones y el esfuerzo humano quedan `None` sin revisión o gold. Los costes son los declarados por `RunStore`, no estimaciones inventadas. Los fixtures no establecen fidelidad semántica ni representatividad.
