# lineagedb
An SQLite graph database CLI for file lineage tracking

## Description
This is a database meant for file lineage tracking and is a drop in CLI to use in pipeline managers such as Nextflow and Snakemake to log the inputs and outputs of your work. While still under development, it is mostly working as intended with some bugs. The database stays clean from duplicate files, nonexistant files, and other issues using file checksums. The visualizer code allows for web app rendering of your graph database although as the DB size grows, its more useful to make direct queries to the embedded database. 

## Note
This may be changed from SQLite to Postgres soon, I would like this manager to support concurrent client connections especially since it will be used in an HPC environment.