# Grafo constitucional de revisiones (CAI-08)

`mason.constitution.graph` proyecta las `PrincipleRevision` y `Relation` ya persistidas en un `GraphSnapshot` inmutable. `build_graph(store, project_id)` valida el snapshot del núcleo, lee el digest de estado antes y después, y falla si el proyecto cambia durante la construcción. No escribe candidatos, revisiones, relaciones, decisiones ni autoridad. No se añadió migración ni dependencia: la tabla de relaciones de CAI-02 sigue siendo la fuente de verdad.

## Contrato

- `GraphNode` referencia proyecto por el grafo, `principle_id`, `revision_id` y digest canónico exacto. Conserva ámbito, condiciones, excepciones, estado de revisión, padre y `source_refs` con IDs/revisiones/digests de fuente y span. No incorpora texto privado de fuentes.
- Una revisión es `current` si no tiene hijos en la misma cadena de identidad. Varias hojas generan `BRANCHED_REVISION_LINEAGE`; ninguna se escoge automáticamente. Una arista cuyo extremo dejó de ser hoja permanece visible, con `current=False`.
- `GraphEdge` conserva ID/digest de `Relation`, extremos exactos, tipo, dirección, estado, ámbito y condición. `authority_verified=False` en CAI-08. Una arista `ACTIVE` de `OVERRIDES` o `EXCEPTION_TO` genera `AUTHORITY_UNVERIFIED`; no se deduce permiso del estado almacenado.
- `GraphIssue` expresa ramas, fuentes no disponibles/no autorizadas, autoridad sin verificar y ciclos. `GraphSnapshot` usa JSON canónico `schema_version="1.0"`, `algorithm_version="1.0"`, orden estable y SHA-256. `export_graph_bytes` y `load_graph_bytes` permiten round-trip estricto; el digest de estado vincula la vista al proyecto. `graph_is_current` considera obsoleta la vista ante cualquier cambio del proyecto.

## Consultas y diagnósticos

`GraphIndex` indexa vecinos, fuentes y aristas una vez. `neighbors` permite recorrer desde el origen de una relación direccional; `equivalent_to` y `conflicts_with` se consultan en ambas direcciones sin duplicar el registro. `by_source` y `by_scope` filtran por vigencia de revisión; `neighbors(current_only=True)` y `relations(current_only=True)` excluyen además relaciones `REJECTED` y `OBSOLETE`. El campo histórico `GraphEdge.current` describe solo la vigencia de sus extremos. La fuente debe estar `ACCEPTED` y tener permiso `CONSTITUTIONAL_SOURCES/ALLOWED`; si cualquier revisión registrada de esa fuente no cumple, se omite del índice con `SOURCE_NOT_AUTHORIZED`. Un span o fuente ausente produce `SOURCE_REFERENCE_UNAVAILABLE`. Esto verifica referencias y permisos almacenados, no el texto contra `DocumentIR`.

`compare_scopes` devuelve `overlap`, `disjoint` o `unknown` usando solo etiquetas explícitas. Etiquetas distintas sin prueba de separación, condiciones y excepciones textuales mantienen incertidumbre. Los ciclos de `REFINES`, `DEPENDS_ON`, `DERIVED_FROM` y `SUPERSEDES` se diagnostican por tipo; `SUPPORTS` admite ciclos. Un ciclo de `OVERRIDES` con ámbitos iguales y sin condiciones/excepciones es coaplicable según estas etiquetas; con texto libre o ámbito incierto se marca posible; si los ámbitos son explícitamente disjuntos, no se llama coaplicable. El grafo no interpreta significado de condiciones, excepciones, `general` ni autoridad normativa.

## Límites y recuperación

Por defecto se aceptan hasta 500 revisiones y 2000 relaciones por construcción; un exceso falla explícitamente. La detección DFS de ciclos y las consultas son locales y offline. El límite evita un recorrido no acotado, pero no equivale a una evaluación de rendimiento para proyectos grandes. Las sugerencias de pares CAI-07 no se convierten en aristas. La creación, aprobación y reemplazo de relaciones sigue usando el repositorio/CAS existente; este servicio solo lee. CAI-09 puede usar la proyección para analizar conflictos y CAI-10 deberá autorizar precedencia y ediciones.
