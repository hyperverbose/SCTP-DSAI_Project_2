from dagster import Definitions
from dagster_dbt import DbtCliResource
from .assets import dbt_bikes_dbt_assets
from .project import dbt_bikes_project
from .schedules import schedules, jobs

defs = Definitions(
    assets=[dbt_bikes_dbt_assets],
    schedules=schedules,
    jobs=jobs,
    resources={
        "dbt": DbtCliResource(project_dir=dbt_bikes_project),
    },
)