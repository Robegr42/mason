# CORPUS-24 — Descontaminación y particiones por grupo

**Estado** · Ruta exacta implementada localmente. CORPUS-22 incorpora la ruta aproximada opcional.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§10.4, 12.1–12.3, 14–16 y §18, lote 24.

**Planes relacionados** · [CORPUS-21](corpus-21-deduplicacion-exacta-persistente.md) · [CORPUS-22](corpus-22-deduplicacion-aproximada-fragmentos.md) · [CORPUS-23](corpus-23-privacidad-filtros-licencias.md) · [CORPUS-26](corpus-26-vistas-finalidad-interoperabilidad.md)

## Objetivo y contratos existentes

Impedir que los datos reservados para evaluación se incorporen a entrenamiento, incluso a través de copias, fragmentos o derivados. `SplitAssignment` admite `train`, `validation`, `test` y `None`. `Partitions.check` enlaza grupos, bytes y contenido de forma transitiva, incluidos puentes sin partición. `SPLIT_CONFLICT` detiene la publicación incompatible. El verificador de manifiestos revisa los registros exportados. La política de manifiestos actual exige `assignment=explicit` y `null_is_train=false`. No hay catálogo externo protegido ni asignador automático.

**Dependencias** · Construir la ruta exacta sobre 21 y el control de acceso de 23. Añadir la ruta aproximada cuando 22 entregue pares verificados. Entregar referencias versionadas a 26. Reservar las evaluaciones de 27 antes de ajustar parámetros.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Ampliar | `mason/data/selection.py` | Exponer componentes estables y restricciones sin perder el comportamiento transitivo existente. |
| Crear | `mason/data/decontamination.py`, `mason/data/splits.py` | Registro autorizado de exclusiones, coincidencias y asignación determinista. |
| Integrar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/exporters/jsonl.py` | Configuración estricta, decisión previa al primer registro y linaje de salida. |
| Versionar | `mason/data/reports/manifests.py`, `mason/data/reports/run_report.py` | Evidencia de grupo, semilla, conjunto protegido, resultados, cobertura y validación. |
| Contrastar | `mason/constitution/evaluation/splits.py`, `mason/contracts/models.py` | Respetar la separación y el acceso a evaluación constitucional sin abrir sus casos reservados. |
| Añadir | `tests/data/test_decontamination.py`, `tests/data/test_splits.py`, `docs/data/splits.md` | Pruebas exactas, aproximadas y de consumidores. |

## Contrato propuesto

1. Registrar cada conjunto de evaluación por proyecto, versión, finalidad, permiso, huella del conjunto, unidad y política de canonicalización. Consumir huellas autorizadas sin importar texto reservado a la vista de entrenamiento. Proteger también las huellas y limitar los datos de los informes.
2. Construir componentes por obra, revisión, relación padre–fragmento, grupo explícito, alias y equivalencia exacta. Incluir pares cercanos según la política de 22. Reservar juntos dos documentos por riesgo de fuga no implica eliminar uno.
3. Mantener asignación explícita por defecto y `null` sin inferir entrenamiento. Un modo nuevo y solicitado puede repartir grupos libres mediante hash estable de semilla y clave canónica, con proporciones validadas. Preservar las restricciones explícitas y distinguir una reserva deliberada de un grupo libre.
4. Rechazar conflictos explícitos. Una coincidencia protegida se excluye o queda en revisión. Una cobertura incompleta, un catálogo requerido ausente o una política incompatible no pueden producir una certificación de ausencia de coincidencias.

## Pasos ordenados

1. Registrar el catálogo y congelar sus versiones antes de procesar. Contrastar documentos completos, párrafos y secuencias con límites documentados. Separar la detección exacta de la generación y verificación de candidatos aproximados.
2. Construir los componentes completos antes de seleccionar representantes. No usar la raíz interna de la estructura de unión como ID persistente. Registrar el cambio de identidad al incorporar miembros o unir grupos históricos.
3. Resolver restricciones, calcular asignaciones y publicar conteos reales por documentos, grupos y tamaño, desviación respecto al objetivo y motivos de exclusión.
4. Introducir una versión de manifiesto para políticas nuevas. Recalcular decisiones desde referencias verificadas, incluidos vínculos con copias excluidas. Mantener lectura de asignaciones explícitas históricas con sus garantías originales.
5. Definir una comprobación final de consumo. Un derivado hereda todos los grupos de entrada. Una combinación de entrenamiento y prueba queda fuera de entrenamiento. Mantener separados los casos de evaluación, preferencias, fuentes y releases constitucionales.

## Pruebas y aceptación

- [x] Un benchmark ficticio, su copia con BOM y un párrafo incrustado en otro documento quedan fuera de entrenamiento.
- [x] CORPUS-22 · La ruta aproximada añade un ejemplo editado y un control negativo etiquetado.
- [x] Conservar los casos de `tests/data/test_curation_regressions.py` sobre grupos transitivos. Variar orden y paralelismo mantiene el reparto con la misma semilla. Un libro y sus fragmentos nunca cruzan particiones.
- [x] Un derivado de prueba y uno mixto se rechazan como entrenamiento. Alterar semilla, catálogo, grupo o padre se detecta al verificar. No se expone texto de evaluación en el informe.
- [x] Ejecutar `.venv/bin/python -m unittest discover -s tests/data`, `.venv/bin/python -m unittest tests.constitution.test_eval_splits` y `git diff --check`.

## Riesgos y decisiones al implementar

Fijar con el mantenedor la política de exclusión y las proporciones antes de activar un reparto automático. Definir cómo congelar asignaciones al crecer el corpus y resolver grupos fusionados. Publicar cobertura medida y límites de detección. Ningún índice permite asegurar ausencia absoluta de contaminación.

## Resultado del incremento

La opción `split_policy` activa los manifiestos 1.2, el catálogo por digest, la evidencia de exclusión por componente y la comprobación de derivados. Se conservan los formatos 1.0/1.1 al omitirla. La política conserva nulos por defecto. Repartir exige semilla y porcentajes explícitos. Las reservas y las coincidencias retienen el componente completo. El agrupamiento enlaza las revisiones de cada fuente y las referencias de padres declaradas en el inventario. La verificación recorre también copias excluidas. Consultar [el contrato local](../docs/data/splits.md).

Los casos sintéticos de `test_decontamination.py` y `test_splits.py` ejercitan copia BOM, línea incrustada, ventana de doce tokens, control negativo, catálogo alterado, asignaciones, reservas, padres y consumo mixto. No se abrieron particiones constitucionales reales. La identidad del grupo cambia al crecer. No se congelan asignaciones entre ejecuciones automáticamente. CORPUS-26 integra las vistas documentales. El caso editado y el control negativo del catálogo aproximado se verifican en `tests/data/test_similarity.py` (CORPUS-22).

### Verificación local

Se comprobó el reparto con la misma semilla en serie y con dos procesos, la herencia de grupos y la exclusión transitiva de un padre protegido, su fragmento y una copia de ese fragmento. El resto de las fuentes conservó su partición nula. La alteración del catálogo impidió verificar la entrega.

Python 3.13.12. Pasaron 257 pruebas distintas. La suite de datos ejecutó 227 casos y después se añadieron y ejecutaron dos más de forma dirigida. También pasaron 16 pruebas de contratos, 5 de fuentes constitucionales y 7 de particiones de evaluación. Pasaron `uv lock --check --offline` y `git diff --check`.
