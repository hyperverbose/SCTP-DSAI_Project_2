# London Bikes Analysis and Dashboard

### Requirements 

1. Set up GCS Application Default Credentials
    ```
    gcloud auth application-default login
    ```  
       
2. A Google Cloud project with the BigQuery API enabled; input your project ID in .env and dbt_bikes/profile.yml.

3. Two environment files are provided:
    - env_dbt(bike) is for dbt modelling and notebooks
    - env_st(bike2) for running the dashboard (app.py)

### Repository Contents

