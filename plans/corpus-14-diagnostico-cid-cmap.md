# CORPUS-14 — Diagnóstico CID, CMap y mapas de caracteres PDF

**Estado:** implementado en el checkout; pendiente de revisión y publicación. **Fuente:** `CORPUS_PIPELINE_SPEC.md` §6.3 y lote 14. La recuperación de caracteres es CORPUS-15; este lote diagnostica y conserva evidencia.

## Objetivo y estado comprobado

Detectar anomalías de mapeo de caracteres por fuente/recurso/página sin adivinar Unicode. CORPUS-12 ya conserva texto de `pypdf`, `Provenance.page` y cobertura por página; CORPUS-13 planifica candidatos alternativos. Ningún módulo actual inspecciona `/Font`, `/ToUnicode`, CMap, `/ActualText` o códigos originales ni distingue un `(cid:123)` literal de un artefacto del extractor. `PDF_COVERAGE` cuenta páginas, pero no verifica fidelidad de caracteres.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/extractors/pdf_characters.py` | Inspección acotada de recursos de fuente, CMap y texto marcado; evidencia tipada por página/fuente/código. |
| Actualizar | `mason/data/extractors/pdf.py` y, si existe, `pdf_backends.py` | Enlazar diagnóstico con página y candidato exacto sin modificar texto extraído. |
| Actualizar si procede | `mason/data/config.py`, `docs/data/pdf.md`, `AGENTS.md` | Límites/versiones de inspección, política de abstención y compatibilidad de revisión. |
| Crear | `tests/data/test_pdf_characters.py`, `docs/data/pdf-characters.md` | Fixtures sintéticos con bytes originales, mapeos y ground truth permitido. |

## Contrato propuesto

- **Evidencia separada:** reporte tipado y versionado por documento/página/recurso con identidad/fingerprint de fuente, subtipo, `Encoding`, `ToUnicode`, `CIDSystemInfo`, mapas disponibles, códigos observados y estado (`mapped`, `partial`, `missing`, `invalid`, `ambiguous`, `unknown`). No atribuir una fuente por nombre de subset únicamente ni exponer bytes privados extensos en diagnósticos o logs.
- **Inspección segura:** recorrer `/Font`, `/DescendantFonts`, `/Encoding`, `/ToUnicode`, `/CIDToGIDMap`, `/FontDescriptor` y `/ActualText` cuando estén presentes, bajo cuotas de streams, CMap, profundidad, recursos y tiempo. Respetar códigos de longitud variable y `codespacerange`; una fuente CID no es automáticamente un error, e `Identity-H`/`Identity-V` no convierten CID a Unicode.
- **Señales de texto:** correlacionar `(cid:n)`, U+FFFD, controles, PUA y secuencias dudosas con recursos/operadores y backend. Un patrón literal en documentación técnica no se marca como fallo sin evidencia del extractor. PUA y símbolos legítimos tampoco se rechazan solo por su rango.
- **Acción conservadora:** no alterar texto, PDF original, `DocumentIR` ni mapeos. Cuando la evidencia material sea insuficiente, diagnosticar incertidumbre y impedir aceptación automática según la política aprobada; el lote 15 decidirá recuperaciones verificables. Un CMap inválido o ausente no habilita completar caracteres con modelos, OCR o frecuencia de palabras.
- **Compatibilidad:** la inspección debe preservar revisiones CORPUS-12 cuando está inactiva. Al activarse, su versión y límites entran en digest/configuración y el reporte queda unido a revisión y candidato exactos. No crear un segundo pipeline ni una autoridad normativa a partir del diagnóstico.

## Pasos ordenados

1. **14.1 — Verificar evidencia disponible.** Medir qué bytes/códigos/fuentes exponen `pypdf` y los adaptadores de CORPUS-13. Registrar lagunas antes de prometer trazabilidad; si se necesita parser acotado de operadores, diseñarlo solo para familias respaldadas por fixtures.
2. **14.2 — Fijar esquema y límites.** Definir identidades por recurso/fingerprint, estados tipados y unión a página/candidato; presupuesto de fuentes, streams, operadores y CMap. Acordar si el reporte vive en diagnósticos IR acotados o artefacto inmutable enlazado.
3. **14.3 — Inspección de fuentes/mapas.** Implementar lectura segura de ToUnicode válido/parcial/ausente/inválido y metadatos relacionados. Conservar códigos originales y longitud solo cuando la evidencia del stream los vincule de forma inequívoca.
4. **14.4 — Detección contextual.** Cruzar anomalías de texto con recursos y candidato; diferenciar literal CID de salida del motor y abstenerse ante ambigüedad. No implementar reparación, inversión de cmap ni fontTools del lote 15.
5. **14.5 — Integración y documentación.** Incorporar reporte al flujo PDF existente, actualizar estado real y comprobar que permisos, vistas, snapshots y ausencia de OCR permanecen intactos.

## Pruebas y aceptación

- Fixtures sintéticos de ToUnicode válido, parcial, ausente y malformado; códigos de longitud variable, CJK/vertical, fuentes subset distintas, `/ActualText`, ligaduras y texto Unicode plausible pero erróneo. Cada diagnóstico indica página/fuente/evidencia sin inventar sustitución.
- La cadena literal `(cid:123)` en un documento técnico se conserva sin marcar como artefacto por coincidencia léxica sola. Fuentes CID válidas y símbolos PUA legítimos no producen rechazo automático. Un mapa insuficiente produce estado `unknown`/`ambiguous` y abstención cuando haya pérdida material.
- No leer imágenes para reconocer glifos, no descargar CMaps/fuentes, no ejecutar modelos ni eludir cifrado. Documentar recursos que `pypdf` no expone y casos imposibles de diagnosticar con certeza.
- Suite de datos Python 3.13, pruebas de límites/seguridad, snapshot y `verify_run`, import ligero, lock si cambia dependencia y `git diff --check`.

## Riesgos y decisiones abiertas

La evidencia de códigos originales puede no estar disponible desde la API de alto nivel; no prometer mapeo por CID si solo se ve texto ya decodificado. Acordar el umbral que convierte un diagnóstico en abstención y la ubicación del reporte antes de cambiar contratos públicos. CORPUS-13 puede seleccionar otro motor; su resultado y la inspección del PDF original deben quedar diferenciados. La recuperación verificable, fontTools y la aplicación de reemplazos corresponden a CORPUS-15.
