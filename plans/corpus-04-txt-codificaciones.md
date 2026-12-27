# CORPUS-04 — TXT y codificaciones

**Estado:** implementado y verificado offline; límites conservadores documentados.

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §7.5, §8, §16 y §18, lote 04.

**Dependencia:** CORPUS-02 y CORPUS-03; DocumentIR y entrada admisible del inventario.

**Resultado esperado:** extractor TXT que decodifica con evidencia, preserva contenido y bloques, emite revisión rastreable y diagnostica binario/ilegibilidad sin sustituciones silenciosas.

## Objetivo

Transformar bytes de TXT en DocumentIR fiel. Conservar caracteres, orden, líneas significativas y procedencia; separar errores de codificación de calidad general y permisos. El lote 04 no exporta corpus JSONL ni aplica normalización global del lote 06.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/extractors/plaintext.py` | Extractor TXT registrado con nombre/versión y resultado tipado. |
| Crear según necesidad | Helpers de codec y reparación local | Decodificación estricta, LF, cambios justificados y abstención. |
| Crear | `tests/data/test_plaintext.py`, `docs/data/plaintext.md` | Ground truth sintético, límites y política documentada. |
| Actualizar | Registro y API `mason.data` | Conectar TXT al inventario sin acoplar CLI, modelos o exportador. |

Reutilizar `source_sha256` para bytes originales. Cualquier cambio de texto/segmentación/política produce derivado y revisión adecuados al contrato documental; no reinterpretar la revisión histórica `utf8` de Constitution.

## Pasos de ejecución

1. **04.1 — Política de codecs.** Orden explícito: BOM, UTF-8 estricto, UTF-16/32 con evidencia estructural, codec regional autorizado y detector opcional validado. Registrar codec, confianza y fallos; Latin-1 no demuestra corrección por decodificar cualquier byte.
2. **04.2 — Diagnóstico.** Distinguir NUL de UTF-16/32 legítimo de binario real; detectar secuencias inválidas, U+FFFD preexistente, controles y codificación mezclada. Fallar o marcar parcial con ubicación y razón, nunca `errors='ignore'`.
3. **04.3 — Bloques conservadores.** Separar solo límites evidentes; preservar párrafos, versos, listas simples, código, saltos significativos y símbolos. Mantener localizadores para spans Unicode exactos.
4. **04.4 — LF y mojibake.** Normalizar CRLF/CR a LF con cambio reportado. Reparar mojibake solo con evidencia y política explícita; conservar original y abstenerse ante ambigüedad. No aplicar NFC, corrección ortográfica ni reglas de prosa a código.
5. **04.5 — Integración.** Registrar extractor TXT y devolver DocumentIR/diagnósticos para entradas admitidas del lote 03. Verificar hash original, versión de extractor y revisión; aislar fallo de un archivo.
6. **04.6 — Pruebas y documentación.** Ground truth sintético para UTF-8/16/32, BOM, Windows-1252 autorizado, errores, NUL/binario, mojibake, LF, acentos, emoji, bidi, versos y código. Comprobar cambios reportados y ausencia de imports ML/OCR.

## Estrategia de pruebas y aceptación

- Los fixtures válidos producen exactamente el texto esperado y límites de bloques rastreables; el original no se altera.
- TXT binario o ilegible se rechaza o marca incierto con razón, sin `ignore` ni sustituciones silenciosas.
- CRLF/CR a LF es determinista; reparación controlada no degrada code, acentos, símbolos ni texto ya válido.
- Un span Unicode con emoji/acentos se resuelve sobre el bloque y revisión correctos.
- Ejecutar pruebas enfocadas de datos y regresiones de CORPUS-02/03 en Python 3.13; no ejecutar modelos ni suite constitucional completa.

## Riesgos y decisiones abiertas

- Detección automática y mojibake tienen falsos positivos: preferir política conservadora y abstención.
- La división en bloques altera IDs/offsets; fijar versión y pruebas para impedir reanclaje silencioso.
- Para documentos enormes, usar decodificación por chunks que respete límites multibyte o una cuota explícita; no afirmar streaming si el archivo se carga entero.
- El soporte de codificaciones regionales y detector opcional debe declararse por perfil, no por suposición de extensión.

## Criterio de terminado

Lote aceptado cuando TXT válido conserva texto y estructura, binario/ilegible no entra como texto íntegro, los cambios quedan reportados y los símbolos/código no se degradan.

## Evidencia de ejecución

- `mason/data/extractors/plaintext.py` implementa decodificación estricta, diagnósticos, límite explícito, LF, reparación condicionada por digest y revisión 1.1; `text_encoding.py` comparte evidencia estructural con el inventario. El registro es explícito y el dispatch de CORPUS-03 sigue controlando la admisión y el hash.
- Python 3.13.12: `python3.13 -m unittest discover -s tests/data` — 29 pruebas superadas (DocumentIR, inventario y TXT). Incluye BOM y órdenes UTF-16/32, evidencia estructural y abstención, Windows-1252 configurado, mezcla sospechosa, colas inválidas, NUL/control, LF, reparación, límites, bidi, versos, código y resolución de span Unicode con aislamiento de revisión. No se ejecutó la suite completa de Constitution ni modelos.
- La evidencia sin BOM no identifica todos los idiomas ni prueba que bytes arbitrarios sean texto; se abstiene con muestras ambiguas. La mezcla no es detectable de forma general y se rechaza la señal implementada sin reconstrucción. La política detallada y la ausencia de detector estadístico calibrado constan en `docs/data/plaintext.md`.
