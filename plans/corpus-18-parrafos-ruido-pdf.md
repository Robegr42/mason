# CORPUS-18 — Párrafos y ruido de capa PDF

**Estado:** implementado en el checkout; pendiente de revisión y publicación. **Dependencia:** contrato geométrico verificable de CORPUS-17. **Fuentes:** `CORPUS_PIPELINE_SPEC.md` §6.4 y lote 18; `docs/data/normalization-quality.md`; planes CORPUS-15 a 17.

## Objetivo y contrato actual

Reconstruir párrafos y cortes de palabra, y excluir de la vista de lectura cabeceras/pies y capas duplicadas solo con evidencia espacial y repetición. Hoy el PDF entrega `pdf_page` por página; la normalización conservadora no aplica reglas de prosa al tipo `pdf_page`. El modelo ya soporta hijos, `paragraph`, cajas y revisiones derivadas, pero no existe un contrato de líneas PDF ni un mapa de supresiones. La deduplicación entre documentos pertenece a CORPUS-21/22, no a este lote.

## Impacto arquitectónico y operaciones previstas

| Operación | Lugar | Contrato |
|---|---|---|
| Crear | `mason/data/normalization/pdf_structure.py` o módulo equivalente del pipeline de datos | Transformación determinista de líneas geométricas a párrafos, guiones, cabeceras/pies y duplicados locales, con decisiones y evidencia por tramo. |
| Actualizar | `mason/data/extractors/pdf_layout.py`, `mason/data/extractors/pdf.py` | Consumir líneas/cajas versionadas de CORPUS-17; emitir texto estructurado o abstenerse antes del snapshot final, sin reabrir/reescribir el original. |
| Actualizar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/reports/` | Opción `pdf.structure` opt-in dependiente de `pdf.layout`; política y cuotas en digest, informe y `verify_run`. |
| Revisar | `mason/data/document.py`, `mason/data/exporters/document.py`, `mason/data/quality/service.py` | Párrafos como hojas y padre `pdf_page` sin texto; preservar anclajes de líneas suprimidas en un recibo verificable, evitar doble renderizado y reevaluar calidad sobre texto resultante. |
| Crear/actualizar | `tests/data/test_pdf_structure.py`, pruebas de pipeline, `docs/data/pdf-structure.md`, `AGENTS.md` | Fixtures positivos/negativos, conservación de procedencia y límites. |

## Contrato propuesto

1. Desactivado por defecto; requiere layout geométrico `ordered` de CORPUS-17. Si layout se abstiene, se mantiene el texto y comportamiento previos, con diagnóstico específico; no se ejecutan heurísticas de eliminación sobre cadenas planas.
2. Unir líneas solo dentro de región/orientación/columna coherente y con espaciado, sangría y tipo compatibles. Conservar listas, versos, código, tablas, fórmulas, citas y notas como límites o casos de abstención; no convertirlos por defecto en prosa. Cada párrafo conserva sus localizadores/cajas de origen.
3. Quitar un guion de final de línea únicamente cuando el corte, la continuidad geométrica y la secuencia de letras sustentan una palabra partida; mantener guiones léxicos y cualquier caso ambiguo. Registrar la regla y los spans de entrada/salida, sin diccionario remoto ni predicción generativa.
4. Clasificar cabecera, pie, número o marca de agua mediante coincidencia normalizada acotada **y** posición/tamaño/orientación repetidos en varias páginas. Un documento corto o evidencia mixta produce abstención. La misma cadena dentro del cuerpo permanece. Ningún bloque se borra del registro: el texto excluido de la vista mantiene su fuente, hash, caja y razón en un recibo/diagnóstico verificable, sujeto a política de retención.
5. Quitar una duplicación de capa solo si texto, cajas, página y superposición prueban equivalencia de dos ocurrencias; conservar duplicados legítimos y texto oculto incierto. Evaluar solapamientos sin inferir visibilidad a partir de una sola señal.
6. Emitir una revisión derivada/informe versionado que preserve linaje hacia la revisión de layout y evidencie cada unión/supresión; `verify_run` valida referencias, conteos y digests. Las vistas por finalidad siguen las mismas reglas de permiso y parcialidad. La estructura no asigna autoridad ni autoriza entrenamiento.

## Pasos ordenados

1. Fijar con CORPUS-17 el formato de líneas, caja, orden, motor, ID y estado de incertidumbre; definir cómo persiste el recibo de exclusión sin duplicar texto en vistas.
2. Crear fixtures multipágina: párrafo cortado, guion léxico, lista/poema/código, cabecera repetida y misma frase en cuerpo, numeración, marca de agua, capa duplicada y texto legítimamente repetido.
3. Implementar por etapas: límites de párrafo; unión/dehyphenation; repetición marginal; overlap. Cada etapa recibe entrada inmutable, genera decisiones trazables y se abstiene con evidencia insuficiente.
4. Integrar configuración, snapshots, vistas, calidad e informe; comprobar rerun determinista, permisos y `verify_run` contra alteración de recibos.
5. Documentar exactamente qué se elimina de la vista y qué se conserva para auditoría; registrar límites sin afirmar precisión universal.

## Pruebas y aceptación

- Un corte sintético recupera la palabra; un guion léxico, una lista y un verso conservan su forma. No se unen líneas entre columnas.
- Cabecera repetida con posición estable sale de la vista, pero la misma frase en el cuerpo permanece; una sola página no basta para eliminar. Numeración variable se trata solo con patrón acotado y posición.
- Dos capas idénticas y superpuestas producen una sola ocurrencia en la vista; dos apariciones legítimas con cajas distintas permanecen. Un solapamiento ambiguo se conserva o abstiene.
- Los recibos permiten rastrear cada salida a líneas de entrada y detectar alteración; `DocumentIR`, TXT/Markdown, calidad y `verify_run` pasan. Con opciones apagadas no cambia CORPUS-12 a 17.
- Suite `tests/data` con Python 3.13, lock offline si cambia dependencia y `git diff --check`; sin OCR, red, modelos ni eliminación del original.

## Riesgos y decisiones abiertas

- El umbral mínimo de repetición y la política de retención del texto suprimido requieren una decisión explícita al implementar, tras medir falsos positivos en fixtures autorizados. Por defecto, la duda conserva contenido.
- La revisión derivada puede situarse en extracción o normalización según el contrato final de CORPUS-17; mantener una sola cadena de linaje y un solo snapshot por revisión.
- No inferir orden de tablas, asociación de notas ni semántica de ecuaciones: CORPUS-19 cubre esos casos. Tampoco confundir duplicado local de capa con deduplicación de corpus.
