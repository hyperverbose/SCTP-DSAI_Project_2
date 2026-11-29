{{
  config(
    materialized='table'
  )
}}

select
    rental_id,
    bike_id,
    duration,
    start_station_name,
    start_date,
    end_station_name,
    end_date    
from {{ ref('stg_hires') }}
