from pathlib import Path

from dagster_dbt import DbtProject

dbt_bikes_project = DbtProject(
    project_dir=Path(__file__).joinpath("..", "..", "..", "dbt_bikes").resolve(),
    packaged_project_dir=Path(__file__).joinpath("..", "..", "dbt-project").resolve(),
)
dbt_bikes_project.prepare_if_dev()