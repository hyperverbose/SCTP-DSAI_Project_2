{{
  config(
    materialized='table'
  )
}}

select
    start_station_name,
    end_station_name,
    extract(year from start_date) as year,
    extract(month from start_date) as month,
    count(*) as hire_count,
    avg(duration) as average_duration
from {{ ref('fact_hires') }}
group by 1, 2, 3, 4
order by 3, 4, 1, 2