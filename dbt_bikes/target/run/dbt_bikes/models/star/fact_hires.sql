
  
    

    create or replace table `academic-arcade-514406-d5`.`dbt_bikes`.`fact_hires`
      
    
    

    
    OPTIONS()
    as (
      

select
    rental_id,
    bike_id,
    duration,
    start_station_name,
    start_date,
    end_station_name,
    end_date    
from `academic-arcade-514406-d5`.`dbt_bikes`.`stg_hires`
    );
  