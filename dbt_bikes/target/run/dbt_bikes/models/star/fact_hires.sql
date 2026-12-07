
  
    

    create or replace table `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`fact_hires`
      
    
    

    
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
from `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`stg_hires`
    );
  