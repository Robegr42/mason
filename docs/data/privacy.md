# CORPUS-23 · Privacidad y retención local

La sección opcional `data_curation.privacy` controla el procesamiento local. Omitirla mantiene el recorrido sin filtros. Una sección vacía activa el rechazo por correos y posibles secretos. La política `local-exclusions-2` amplía la inspección a metadatos y texto combinado. Por ello algunos documentos antes admitidos pueden quedar bloqueados. Los digest de configuraciones que activan privacidad cambian. Se conservan las opciones anteriores `exclude_emails`, `exclude_secrets` y `allowed_licenses`.

## Ejemplo de configuración

Integrar estas opciones en la sección existente del proyecto.

```yaml
data_curation:
  privacy:
    allowed_licenses: ["CC0-1.0", "CC-BY-4.0"]
    license_mode: review_unknown
    actions:
      secret: reject
      email: quarantine
      ssn: reject
      repetition: flag
    withhold_on_flag: [training]
```

| Acción | Resultado |
|---|---|
| `pass` | Desactiva la comprobación de esa regla. |
| `flag` | Registra el motivo. Permite retener el texto y, salvo restricción explícita, continuar con las vistas autorizadas. |
| `quarantine` | El estado del documento es `rejected` con recibo de revisión. No guarda una copia nueva de su contenido. |
| `reject` | Excluye sin posibilidad de aprobación por recibo. |

Prevalece la acción más restrictiva de cada etapa. El código principal se desempata alfabéticamente. Las reglas se configuran por ejecución. Para aplicar distintas políticas por perfil se necesitan configuraciones distintas. No combinar `actions.email` y `exclude_emails`, ni `actions.secret` y `exclude_secrets`. Un fallo de detección rechaza con `PRIVACY_UNAVAILABLE` sin copiar datos de la excepción.

`withhold_on_flag` puede restringir `training`, `knowledge`, `constitutional_sources` y `evaluation` en las decisiones del índice. Las vistas de entrenamiento, conocimiento y fuentes constitucionales aplican la restricción sin requerir el índice. Ver [lectores y permisos vigentes](views.md). La candidatura para evaluación no da acceso a sus datasets. Una restricción de vista permite guardar el snapshot. Usar rechazo o cuarentena si el texto no debe persistir. La verificación de permisos sigue siendo obligatoria para cada consumidor.

### Licencias

- Sin modo ni lista, la licencia no afecta a la decisión. Con lista y sin modo, se exige coincidencia literal.
- `allowlist` requiere una lista no vacía. `review_unknown` pone en cuarentena licencias ausentes y `reject_unknown` las rechaza. Ambos rechazan una licencia declarada fuera de la lista si hay lista.
- `report_only` señala ausencias o discrepancias sin cambiar permisos. Si se configura `withhold_on_flag`, también se aplica a este aviso.

La licencia procede de `SourceRecord.license`. Una cadena declarada no constituye una evaluación jurídica. Un origen ausente o un estado de fuente no aceptado conserva el rechazo previo del pipeline.

## Revisar una cuarentena

Leer en el informe local el diagnóstico `PRIVACY_DECISION` cuya acción sea `quarantine`. Revisar el original únicamente en el entorno autorizado. Para una decisión de una persona responsable, añadir a la misma política una lista `reviews` con los campos siguientes.

```yaml
reviews:
  - id: "<review_id de 64 caracteres hexadecimales del recibo>"
    reviewer: editor-local
    decision: allow
```

Sustituir el marcador por el ID real y usar una nueva ejecución. Las decisiones posibles son `allow` o `deny`. El recibo vincula la fuente completa, incluidos bytes, proyecto, permisos y revisión, el formato, la etapa, la política efectiva sin la lista de revisiones y, para contenido, la revisión documental. Un cambio genera otra identidad. Una aprobación queda registrada como aviso revisado y solo levanta esa cuarentena. Las demás reglas, etapas, bloqueos y permisos siguen vigentes. Puede haber primero una cuarentena de licencia y después otra de contenido.

La configuración es local y de confianza. El identificador del revisor declara autoría y no aporta autenticación. Proteger su escritura. El modo de revisión acepta la conservación del texto original sin redacción. No se incluye reescritura ni publicación de datos personales por defecto.

## Cobertura y límites

La primera etapa comprueba licencia y metadatos declarados. La segunda inspecciona texto de bloques, atributos, procedencia, diagnósticos del documento, concatenación de hojas, vista y versiones extraída y normalizada. Ocurre antes de escribir nuevos snapshots y checkpoints. Los nombres con patrones detectados se sustituyen por identificadores opacos en rutas de informe y sus referencias. Los errores de archivo se resumen. El almacenamiento y los diagnósticos técnicos se consideran restringidos.

La detección cubre patrones de correo, marcadores habituales de credenciales y números en formato de seguridad social estadounidense con etiqueta. La repetición es opcional y mide las primeras 128 líneas de hasta 65 536 caracteres. Señala una misma línea en al menos tres cuartas partes de una muestra de ocho líneas no vacías o más. Puede afectar poemas o formularios, por lo que se recomienda comenzar con un aviso. Estas señales no detectan toda la información personal, ni garantizan anonimización. Mantener nombres, identificadores, registros externos y rutas de trabajo libres de datos sensibles.

## Métricas y retención

```python
from datetime import date
from mason.data import load_report_entries
from mason.data.privacy import privacy_summary
from mason.data.retention import simulate_retention

entries = load_report_entries(result.run_dir / "reports/documents.jsonl")
summary = privacy_summary(entries)
preview = simulate_retention(config.project.storage_root, config.project.id,
                             {result.run_dir: None}, as_of=date.today())
```

El resumen cuenta una vez por documento evaluado la acción más restrictiva y cada motivo. Distingue etapas, formato, perfil e idioma declarado o `und`. Las entradas sin recibos, por ejemplo omisiones del inventario, quedan fuera. Los grupos pequeños son sensibles. No compartir los desgloses sin revisión.

La simulación recibe todas las ejecuciones que se quieran contrastar, con fecha de vencimiento explícita por ruta o `None` para conservación. Acepta referencias protegidas en `held_revisions`. Verifica ejecuciones y considera padres de normalización y revisiones compartidas. Devuelve ejecuciones vencidas, candidatos a revisión y revisiones protegidas. No descubre consumidores externos ni inspecciona de forma exhaustiva las copias de seguridad, la caché y el índice. Nunca elimina datos. Un informe de vencimientos no autoriza una purga.
