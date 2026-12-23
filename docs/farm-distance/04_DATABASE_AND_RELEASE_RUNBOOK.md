# Database readiness, deployment runbook and staging checklist (Phases 5 and 9)

Nothing here has been executed against production or staging. All database testing was on
disposable local PostgreSQL databases that were dropped afterwards.

## Part 1. Database release readiness

Migrations: broiler 0092_farmpickuppoint_and_more and 0093_routingusage_... Both are new tables
only. Neither alters, copies or deletes anything in an existing table, so there is no data
migration, no long lock on a large table, and no change that old code could trip over.

| Check | Result |
|---|---|
| Dependencies | 0092 depends on 0091_lifting_signatures and the user model; 0093 depends on 0092. origin/main's newest broiler migration is 0091, so the numbers do not clash. If another branch adds a 0092 first, one of them must be renumbered before merge |
| Execution order | 0092 then 0093, automatic |
| Foreign keys | broiler_farmpickuppoint.created_by_id to auth_user(id), deferrable. broiler_routingusage has none |
| Indexes | pickup point: primary key, index on created_by_id, unique index on (created_by_id, name). usage: primary key, unique index on (day, provider) |
| Constraints | unique (user, name) for pickup points; unique (day, provider) and CHECK (units >= 0) for the usage counter |
| Data deletion behaviour | Deleting a user deletes that user's saved pickup points (cascade). Deleting nothing else touches these tables. RoutingUsage rows are daily counters and are never deleted by the code |
| Rollback | Verified on a scratch database: migrate broiler 0091 drops both tables; migrate forward recreates them. Rollback destroys any saved pickup points and usage counts |
| Idempotence | makemigrations --check reports no changes, from the committed tree rebuilt in a clean folder |
| PostgreSQL compatibility | Run on the local PostgreSQL (version 18 behaviour, NOT NULL constraints listed). CI uses postgres:18. Production's version is not known to me; the SQL is plain and works on any supported version |
| Reproduction | The committed tree was extracted with git archive into an empty folder (no .env); manage.py check, makemigrations --check and 133 feature tests passed |

Not verified: behaviour under concurrent migration by several app instances (Django's own
guard applies, and the tables are tiny); production's actual PostgreSQL version.

## Part 2. Production migration checklist

Important fact about this project's deployment: the run command is
`python manage.py migrate --noinput && ... gunicorn ...` (Procfile and DEPLOYMENT.md), and
production deploys from main on every push or merge (CI does not gate it). So the migrations run
by themselves the moment the merged code starts. There is no separate migration step to hold
back. The backup therefore has to be taken before the merge, not after.

1. Pre-migration backup (before the merge is pressed)
   - Confirm a managed-database backup exists from the last 24 hours in the DigitalOcean database
     page, or take one now from the Data Backup screen (the databackup app) / pg_dump with the
     PostgreSQL 18 tools.
   - Note the time and the backup name in the release record.
2. Backup verification
   - Restore the backup into a disposable database (the Data Backup screen has "Test restore")
     and count rows in three large tables against production.
3. Migration execution
   - Happens at start-up of the new release. Watch the deploy log for
     "Applying broiler.0092 ... OK" and "Applying broiler.0093 ... OK". If either fails, gunicorn
     does not start and the previous release keeps serving (App Platform keeps the old
     deployment until the new one is healthy; confirm this in the dashboard setting).
4. Post-migration verification (read-only)
   - In a Django shell or the database console: the two tables exist; django_migrations has both
     rows; select count(*) from broiler_routingusage is 0 or small.
   - Open Broiler, Tools & Utilities, Farm Distance Finder; the page loads.
5. Rollback procedure
   - Code problem, tables fine: redeploy the previous commit (4baedc34 or whatever production ran).
     Old code ignores the two new tables. This is the normal and safe rollback. Leave the tables.
   - Only if the tables themselves must go: with the old code stopped,
     `python manage.py migrate broiler 0091`. This deletes saved pickup points and usage counts.
6. Recovery plan
   - If data in an existing table is damaged (not expected: these migrations do not touch them),
     restore the backup from step 1 into a new database, compare, and repoint or copy the
     affected rows; do not restore over production blindly.

## Part 3. Deployment runbook (do not execute without approval)

Everything below waits for explicit approval. The branch has not been pushed.

1. Feature branch verification
   - Branch feature/farm-distance-finder at 8d7b4c4b. Rebuild from git archive and run the 133
     feature tests (done, passed). Re-run after any new commit.
2. Code review
   - Another person reads the diff (57 files, 6,222 added lines). Highest-attention files:
     broiler/views_route_planner.py (server recalculation, rights), broiler/services/routing.py
     (quota, cache, providers), broiler/views_farm_distance.py (finder endpoints),
     user/access.py and user/services/record_reach.py (rights and scope).
3. Merge approval requirements
   - Written approval from the owner. Pull main first and read what came in (project rule).
     Re-run the full suite on the merged result. Do not push local main. Remember: merging to
     main is deploying to production.
   - Fix the CI cache-busting failure first (see the test report), or accept a red build knowingly.
4. Database backup: Part 2, steps 1 and 2.
5. Migration execution plan: Part 2, step 3 (automatic at start).
6. Environment variable configuration (DigitalOcean dashboard, not git)
   - First release: change nothing. Defaults keep the public OSRM demo and public Nominatim, so
     the feature works for evaluation with labelled estimates when they fail.
   - Before real use: the settings in 01_ROUTING_PROVIDER_ASSESSMENT.md section 6.
7. Routing provider activation steps (only after the provider decision and approval)
   - Create the key or the server. Set ROUTING_PROVIDER, ROUTING_API_KEY or ROUTING_BASE_URL,
     ROUTING_TIMEOUT=8. Set ROUTING_DAILY_LIMIT first, then the others.
   - Check one known farm distance against a trusted figure. The screen must say "By road".
   - Set ROUTING_ALLOW_PUBLIC_SERVICE=False; `manage.py check --deploy` shows no broiler.W001.
8. Provider quota configuration
   - A daily limit greater than 0, a budget cap and alert in the provider console, and a calendar
     reminder to compare the RoutingUsage table with the first invoice.
   - Do not activate a paid provider until the planner throttle (security finding M1) is in.
9. API key security
   - Key restricted to the server's address or to the routing API only; stored only as an
     encrypted environment value; rotate on any suspicion; never in .env files in the repo, chat
     or tickets.
10. Static file collection
    - The build runs collectstatic. A dry run on this branch passes. The changed scripts and
      styles carry ?v=20261222 so browsers fetch the new ones. Ask staff to press Ctrl+F5 once.
11. Service restart procedure
    - The deploy restarts the app. After an environment-only change use the dashboard's restart.
      Note: gunicorn workers each keep their own cache, so a restart clears answer caches.
12. Smoke tests (a person with Administrator rights, after the deploy)
    - Dashboard loads; the Farm Distance widget shows and its map draws.
    - Tools & Utilities menu lists the six screens for an administrator and fewer for a limited
      group.
    - Finder: pick the Akbarpur office, one farm, "Find distance": figure appears, says "By
      road" or a labelled estimate.
    - Compare three farms; export to Excel; the file opens and says how it was calculated.
    - Planner: plan a round of three farms, save, open in Route History, edit and delete a test
      round (use a clearly named test round and remove it).
    - A branch-limited login sees only its branch's farms.
    - Phone app (current build): Route History opens; Edit and Delete show only for rights holders.
    - Admin > Alerts: no error entries about routing.
13. Monitoring
    - Watch for 429 and 503 from /farm-distance-finder/ endpoints, the RoutingUsage count against
      the limit, the share of answers that are estimates, gunicorn worker timeouts, and slow
      requests over 10 seconds. Alert if estimates exceed 20% for an hour.
14. Rollback procedure: Part 2, step 5. Also reset provider variables to the defaults; the
    straight-line fallback then keeps every screen working.

## Part 4. Staging deployment checklist

There is no staging environment I can see in the repository (.do/app.yaml is a template; the real
spec is in the dashboard). The checklist assumes a second App Platform app, or a droplet, with
its own database.

- [ ] Separate app and a separate database restored from a recent backup (never production's
      database, never production's keys).
- [ ] Deploy branch feature/farm-distance-finder (not main). Auto-deploy for main must not point at it.
- [ ] Provider: ROUTING_PROVIDER=straight at first; then the self-hosted OSRM if built.
      GEOCODING_PROVIDER=off. No paid key.
- [ ] Outbound SMS and WhatsApp disabled (the tests can send real messages with the live gateway
      settings; do not copy those settings to staging).
- [ ] Migrations applied by the start command; both listed in the deploy log.
- [ ] Full smoke test list from Part 3 step 12.
- [ ] Road-quality check: 20 known farm-to-farm trips against trusted figures.
- [ ] Load sanity (not production): 30 browsers doing a compare of 100 farms; watch worker
      timeouts and memory.
- [ ] Rollback rehearsal: redeploy the previous commit; confirm the app runs with the two tables
      present, then migrate back to 0091 on staging and forward again.
- [ ] Phone app on a test account: the flows in the mobile report; the app needs no rebuild for the
      screens already shipped, but the new Edit and Delete are in the phone code and need an
      over-the-air update or build (decision for the owner).
