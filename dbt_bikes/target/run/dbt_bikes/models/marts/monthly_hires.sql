
  
    

    create or replace table `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`monthly_hires`
      
    
    

    
    OPTIONS()
    as (
      

select
    start_station_name,
    end_station_name,
    extract(year from start_date) as year,
    extract(month from start_date) as month,
    count(*) as hire_count,
    avg(duration) as average_duration
from `project-3abb2516-714a-48f9-8a7`.`dbt_bikes`.`fact_hires`
group by 1, 2, 3, 4
order by 3, 4, 1, 2
    );
  