import sys

from edupage_api import Edupage
from edupage_api.plans import PlanMaterialType

edupage = Edupage()
edupage.login(
    "Username (or e-mail)",
    "Password",
    "Subdomain of your school (SUBDOMAIN.edupage.org)",
)

plans = edupage.get_plans() or []

if not plans:
    print("No subject plans were returned for this account.")
    edupage.logout()
    raise SystemExit(0)

for plan in plans:
    print(f"[{plan.plan_id}] {plan.subject} ({plan.class_name})")

plan_id = int(sys.argv[1]) if len(sys.argv) > 1 else plans[0].plan_id
plan = edupage.get_plan(plan_id, include_materials=True)

if plan is None:
    print(f"Could not read plan {plan_id}.")
    edupage.logout()
    raise SystemExit(1)

taught = sum(1 for topic in plan.topics if topic.done)
print(f"\nPlan {plan_id}: {taught}/{len(plan.topics)} topics taught\n")

for topic in plan.topics:
    print(f"{'✔' if topic.done else '✘'} {topic.name}")

    for material in topic.materials:
        if isinstance(material.material_type, PlanMaterialType):
            label = material.material_type.name.lower()
        else:
            label = material.kind or "material"

        print(f"    - {material.name} ({label})")

edupage.logout()