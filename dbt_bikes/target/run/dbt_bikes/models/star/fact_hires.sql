
  
    

    create or replace table `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`fact_hires`
      
    
    

    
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
from `project-e798464b-cd8b-491d-95d`.`dbt_bikes`.`stg_hires`
    );
  