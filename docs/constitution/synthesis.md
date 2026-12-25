# Síntesis y validación intrínseca (CAI-11)

`mason.constitution.synthesis` ofrece `synthesize` y `validate_draft_intrinsically` sin proveedor de modelos ni red. La selección explícita identifica revisiones exactas; `SelectionMode.ALL_APPROVED_CURRENT` es una alternativa optativa. La composición conserva el texto, condiciones, excepciones y referencias de cada revisión incluida, y separa el contenido del estado y las decisiones del borrador.

```python
from mason.constitution.synthesis import SynthesisConfig, synthesize

config = SynthesisConfig(policy_ref=policy_ref)
result = synthesize(
    project_id, [revision_id], config,
    store.get_state(project_id).digest_sha256,
    store=store, reader=curated_reader,
)
print(result.draft.status, result.report.blocked)
```

`policy_ref`, la revisión aprobada, el repositorio y, cuando proceda, el lector curado deben existir previamente. El resultado incluye borrador, composición, informe, estado y run. Una selección vacía, una revisión propuesta o evidencia documental obligatoria no verificable produce bloqueadores; un borrador sin bloqueadores queda `REVIEWABLE`. El informe enumera hallazgos y cobertura, incluyendo incertidumbres que no equivalen a una comprobación positiva. Las reglas de conflictos son conservadoras y no prueban consistencia semántica.

La política de autoridad se suministra explícitamente mediante `AuthorityPolicy`; no se infiere legitimidad de las fuentes ni de la posición del texto. `SynthesisConfig` permite exigir evidencia o autoridad a todas las normas. La verificación textual requiere un lector curado; un hash de span por sí solo no demuestra el texto.

La persistencia SQLite guarda composición e informe inmutables mediante CAS junto al borrador. `validate_draft_intrinsically` vuelve a evaluar un borrador y persiste el informe; un informe histórico sin composición no habilita validación humana. En proyectos gobernados, `validate_draft` exige además un informe vigente sin bloqueadores, ligado al contenido exacto, y la autorización de CAI-10. Ni el informe ni `VALIDATED` equivalen a ratificación o release. Los borradores históricos siguen siendo legibles, pero requieren revalidación antes de una nueva decisión.
