.PHONY: up down logs seed cycle loop settle ingest viz clean

up:        ## start FalkorDB + MongoDB
	docker compose up -d

down:      ## stop stores
	docker compose down

logs:
	docker compose logs -f

seed:      ## generate a synthetic replay slate for the mock source
	python -m dk_edge.cli seed

cycle:     ## run ONE build-measure-learn cycle (paper mode)
	python -m dk_edge.cli cycle

loop:      ## run the orchestrator daemon (continuous)
	python -m dk_edge.services.orchestrator

viz:       ## interactive LangGraph architecture viewer (no infra needed)
	DK_EDGE_STORE=memory python -m viz.server

ingest:    ## run the ingestion service once
	python -m dk_edge.services.ingestion

settle:    ## run the settlement service once
	python -m dk_edge.services.settlement

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
