# Hand Picked inbox trust

Set `HOMEBASE_HANDPICKED_TRUST=1` when starting the kit to require approval for inbox-card actions whose classification lacks matching evidence. This includes old cards, fallback classifications, warnings, and cards whose source file changed. Tools that already require approval keep that requirement. Blocked tools stay blocked. Direct calls to preparation tools also require approval because they have no verified inbox card. Processing the inbox can still stage cards for review.

On a machine with a local Lemonade model that supports the Homebase classifier schema, run this from the repository root before enabling trust:

```sh
.venv/bin/python -m apps.homebase.handpicked_trust apps/homebase/handpicked-demo-labels.json \
  --inbox-root apps/homebase/samples > /tmp/homebase-handpicked-candidate.json
```

After a successful run, use its output as `apps/homebase/sandbox/handpicked_trust.json`. Pass `--profile` if you started the server with a profile flag. Use the same model, endpoint, and settings on both commands. The output contains aggregate counts and identifies the classifier revision. Keep a labelled sample representative of the inbox you will use. For your own data, provide a JSON object mapping sandbox-relative paths to the types you assigned by hand. Keep evaluation items out of classifier prompt examples.

The trust panel displays the correct classifications out of the larger of the actual-type and predicted-type counts. A type requires at least ten examples on both sides and 90% accuracy by that measure. Missing or invalid results leave inbox actions in manual review. The small fictional demo sample is for demonstration.
