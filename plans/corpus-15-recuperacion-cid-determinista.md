# CORPUS-15 — Recuperación CID determinista

**Estado:** implementado en el checkout; pendiente de revisión y publicación. **Base:** `feat/corpus-pipeline` en `0cfbe5a`, `CORPUS_PIPELINE_SPEC.md` §6.3 y lote 15. Las reglas de este plan son propuestas; el checkout y las decisiones del mantenedor prevalecen.

## Objetivo y estado comprobado

Recuperar texto de capa PDF existente solo cuando los códigos originales, la fuente aplicable y un mapa Unicode inequívoco permiten demostrar cada sustitución. CORPUS-14 ya inspecciona recursos, CMap, `ToUnicode`, `ActualText` y códigos observados mediante `CharacterInspector` en `mason/data/extractors/pdf_characters.py`; el informe omite texto y secuencia de ocurrencias, y la página con pérdida material se abstiene antes de crear un bloque aceptable. CORPUS-13 aporta candidatos por página de `pypdfium2` y `pdfminer.six`. No existe `PDFCharacterResolver`, aplicación de mapas a texto, dependencia directa de `fontTools` ni opción de recuperación.

La recuperación pertenece al `PdfExtractor` existente, antes de su abstención por `material_loss`. El PDF original, el resultado crudo de cada backend y la evidencia de CORPUS-14 siguen identificables. Una salida aparentemente legible no prueba fidelidad semántica.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta orientativa | Contrato |
|---|---|---|
| Crear | `mason/data/extractors/pdf_recovery.py` | `RecoveryCandidate`/evidencia interna inmutable, reconstrucción acotada de ocurrencias y decisión `recovered`/`abstained`; sin reescribir el PDF. |
| Actualizar | `mason/data/extractors/pdf_characters.py` | Exponer al resolver, solo en memoria, secuencia ordenada de códigos y fuente/recurso exactos; conservar el informe público acotado y sin texto. Reutilizar lexer, CMap y cuotas existentes. |
| Actualizar | `mason/data/extractors/pdf.py` | Opt-in de recuperación antes de decidir bloque/página; candidato recuperado con motor, versión, mapa y digest de evidencia propios en `Provenance`. Mantener fallback y cobertura existentes cuando está inactivo. |
| Evaluar/actualizar | `pyproject.toml`, `uv.lock` | `fontTools` como extra opcional solo si aporta una familia verificable; comprobar versión, licencia, Python 3.13, límites y carga perezosa antes de fijar dependencia. |
| Actualizar | `mason/data/config.py`, `mason/data/pipelines/txt.py`, `mason/data/quality/service.py` | Opción PDF explícita, digest/versiones, gate de calidad basado en evidencia; sin segundo runner ni permisos nuevos. |
| Crear/actualizar | `tests/data/test_pdf_recovery.py`, `docs/data/pdf-recovery.md`, `docs/data/pdf-characters.md`, `AGENTS.md` | Fixtures, límites, cobertura real y estado de arquitectura. |

## Contrato propuesto

- **Activación y compatibilidad:** `pdf.character_recovery` opt-in requiere diagnóstico de caracteres activo. Sin activarlo, texto, diagnósticos, revisión y `verify_run` de CORPUS-12 a 14 permanecen iguales. Versionar política, cuotas, mapas y versión de dependencias en el digest; no aceptar una configuración de recuperación con diagnóstico desactivado.
- **Prueba de correspondencia:** cada sustitución debe seguir una ruta verificable `(recurso/fingerprint, código original y longitud, ocurrencia, mapa aplicable) → Unicode`. Priorizar `ToUnicode` válido y `ActualText` acotado; para fuentes simples, codificación/`Differences` y nombres de glifo con tabla local inequívoca. Probar `Encoding CMap → CID → CIDToGIDMap → cmap de fuente embebida` solo para subtipos respaldados por fixtures. `Identity-H/V` y el número CID nunca son Unicode por sí mismos.
- **Aplicación:** reconstruir únicamente tramos cuya secuencia y orden puedan alinearse con operadores de contenido; conservar ligaduras y secuencias Unicode válidas. No mezclar fragmentos de motores sin alineación demostrada. Comparar resultado reconstruido con candidatos existentes; una divergencia no explicada fuerza abstención. Registrar diferencias, mapa/fuente/versión y digest, sin copiar texto privado al diagnóstico.
- **Fallo conservador:** CMap inválido, códigos ambiguos, falta de mapa, fuente no reversible, límite agotado o texto plausible pero no verificable permanecen `uncertain`/parciales. No completar con frecuencia de palabras, modelos, OCR, imágenes ni tablas remotas. El gate binario y `allow_partial_documents` siguen gobernando exportación.
- **Límites:** cuotas por código, fuente, stream, página y documento; cargas de fuentes embebidas perezosas y acotadas. Si `fontTools` no ofrece cancelación/uso de memoria verificables en proceso, aislar esa ruta con timeout y memoria antes de aceptar PDFs hostiles.

## Pasos ordenados

1. **15.1 — Medir contratos y familias.** Probar con fixtures qué secuencia de ocurrencias conserva el analizador de CORPUS-14 y qué mapas puede resolver sin releer el PDF. Seleccionar familias iniciales verificables; documentar por separado fuentes CID Type0/CFF y Type2/TrueType, `usecmap` externo y casos no reversibles.
2. **15.2 — Fijar evidencia y compatibilidad.** Definir objeto interno de ocurrencia y candidato, estados, digest y procedencia. Decidir explícitamente qué evidencia entra en diagnóstico/snapshot y cómo se preserva el candidato original sin datos sensibles completos.
3. **15.3 — Implementar recuperación por rutas probadas.** Empezar por `ToUnicode` y `ActualText` inequívocos; añadir codificaciones simples y, si las pruebas lo justifican, `fontTools` para fuente embebida con subtipo admitido. Cachear por fingerprint de recurso + mapa + versión, nunca por nombre de subset.
4. **15.4 — Integrar decisión y gates.** Ejecutar resolver solo ante pérdida recuperable y opción activa; revalidar caracteres, cobertura y consistencia por página antes de crear `Block`. Mantener la procedencia del motor original y añadir linaje de transformación; actualizar calidad solo si la evidencia demuestra que el bloqueo se resolvió.
5. **15.5 — Documentar y verificar.** Registrar familias soportadas y no soportadas, cuotas, dependencia opcional y decisiones de abstención. Mantener `DocumentIR` 1.1, vistas y verificador existentes.

## Pruebas y aceptación

- Fixtures sintéticos con bytes y ground truth para `ToUnicode` válido/parcial, códigos de 1–4 bytes, `ActualText`, ligaduras, CJK horizontal/vertical, fuente simple con `Differences`, dos subsets del mismo nombre y, si se admite, fuente embebida con `CIDToGIDMap`/cmap inequívocos. Cada carácter recuperado debe tener ruta de evidencia y código original exactos.
- Casos negativos: mapa duplicado/conflictivo, `usecmap` no disponible, `Identity-H/V` sin mapa Unicode, GID con varios Unicode, CID literal, PUA legítimo, secuencia no alineable, límite y dependencia ausente. No publicar texto inventado ni aceptar una página parcialmente perdida.
- Regresión opt-in/off, fallback seleccionado, permisos, `split`, snapshots, `verify_run`, import ligero, lock offline, `git diff --check` y suite de datos Python 3.13. Medir tiempo/RSS de rutas de fuentes antes de proclamar límites de producción.

## Riesgos y decisiones previas a la implementación

El informe de CORPUS-14 conserva códigos agregados pero no posiciones; la implementación debe demostrar alineación por ocurrencia antes de sustituir texto. Definir qué familias de fuentes embebidas entran en el primer lote y si `fontTools` necesita proceso aislado. No hay corpus PDF humano etiquetado para calibrar una aceptación probabilística: mantener decisión binaria y documentar cobertura por familia. CORPUS-16 puede reparar estructura después, pero una reparación nunca valida un mapa Unicode.
