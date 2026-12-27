# Each command is one step. "make up" runs first where a database is needed.
SHELL := /bin/bash
# Without this, "command | tee file" would hide an error of the command.
PIPE := set -o pipefail;

RUN := uv run python -m repair_agent
PSQL := docker compose exec -T postgres psql -U repair -d repair
MONGO := docker compose exec -T mongo mongosh --quiet repair

.PHONY: up load cases day cutoff talk studio test show stack stack-day load-test save-records results trace-good trace-failed down clean

up:            ## start PostgreSQL and MongoDB and wait until they are ready
	docker compose up -d --wait postgres mongo

load: up       ## create the tables and load fresh mock data
	$(RUN) load

cases: up      ## run the 8 test cases and 4 variants with the real model
	$(RUN) cases

day: up        ## run all 10 calls and the decision agent with the real model
	$(RUN) day

cutoff: up     ## after "make day": give slots that no human decided on to the waiting list
	$(RUN) cutoff

save-records: up  ## after a MongoDB failure: copy what is missing
	$(RUN) save-records

talk: up       ## type as the customer yourself; choose one with VISIT=4. ASK=1: the agent first asks for the language
	$(RUN) talk --visit $(or $(VISIT),8) $(if $(ASK),--ask-language)

studio: up     ## see and run both graphs in LangGraph Studio (opens the browser)
	LANGSMITH_TRACING=false uv run --with "langgraph-cli[inmem]==0.5.2" langgraph dev --no-reload

test: up       ## run the tests with a fake model
	uv run pytest -q

show: up       ## table schema, schedule query, one MongoDB document, human cases
	@echo "== PostgreSQL: tables =="; $(PSQL) -c '\dt public.*'
	@for t in customers technicians visits slot_bookings waiting_list calls call_days call_responses human_cases final_schedule; \
		do $(PSQL) -c "\d $$t"; done
	@echo "== PostgreSQL: queries/schedule_by_technician.sql =="; cat queries/schedule_by_technician.sql
	@$(PSQL) < queries/schedule_by_technician.sql
	@echo "== MongoDB: queries/one_call.js =="; cat queries/one_call.js; $(MONGO) < /dev/null --eval "$$(cat queries/one_call.js)"
	@echo "== MongoDB: queries/human_cases.js =="; cat queries/human_cases.js; $(MONGO) < /dev/null --eval "$$(cat queries/human_cases.js)"

stack:         ## start the databases, the API and 3 workers in Docker
	docker compose up -d --build --wait --scale worker=3

stack-day:     ## after "make stack": load mock data, start the day through the API, wait, show the result
	$(RUN) load
	$(RUN) stack-day

load-test: up  ## 500 made-up customers with 1 worker and then 3, with a fake model
	$(PIPE) uv run python -m load_test.run | tee results/load_test.txt

results: up    ## run everything again and save the real output in results/
	$(PIPE) $(RUN) cases | tee results/test_cases.txt
	$(PIPE) $(RUN) cases --only language | tee results/language_question.txt
	$(PIPE) $(RUN) day | tee results/full_day.txt
	$(PIPE) (echo "Data saved by the full day in full_day.txt (model: claude-haiku-5-5)."; echo; $(MAKE) -s show) | tee results/databases.txt
	$(PIPE) (echo "A human releases visit 3. Its held slot goes to the waiting list."; echo; $(RUN) human release 3) | tee results/human_release.txt
	CUTOFF_TIME=23:59 $(MAKE) stack  # so that an evening run also shows the day before its cut-off
	$(RUN) load
	$(PIPE) (echo "The full day with 3 workers in Docker (model: claude-haiku-5-5)."; echo; $(RUN) stack-day) | tee results/three_workers_day.txt
	$(PIPE) (echo "The cut-off after the day in three_workers_day.txt, with no human decisions."; echo; $(RUN) cutoff) | tee results/cutoff.txt

trace-good: up    ## send one successful call to LangSmith
	$(RUN) cases --only normal-confirm --trace

trace-failed: up  ## send one call to LangSmith in which the model times out
	$(RUN) cases --only 7 --force-timeout --trace

down:          ## stop the databases and keep the data
	docker compose down

clean:         ## stop the databases and delete this project's data
	docker compose down --volumes
