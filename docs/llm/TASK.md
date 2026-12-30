# What the pipeline does

Samuel rewrites the Skills and Projects sections of a resume to match a job description. It leaves all other sections in place.

## Step 1: Parse the job description

The JD Parser skill reads the pasted job text. It returns structured needs: hard needs, preferred skills, seniority, and keywords.

## Step 2: Rank projects

The Project Matcher skill compares synced GitHub repos to those needs. It uses LLM ranking, not vector search. Ranked repo identities are verified against the synced sources.

## Step 3: Rewrite Skills and Projects

The writer makes separate evidence-based calls for Skills and Projects when each has evidence. Skills must be supported by the resume or verified synced repos. Project bullets use project-specific source facts; they cannot invent tools, outcomes, or metrics. The job description guides relevance but is not evidence.

## Step 4: Check ATS score

A deterministic engine estimates the resume's match to the job description. It does not predict a real ATS decision. With a threshold set, retries stop when it is met, scores stagnate, or the iteration cap is reached.

## Step 5: Return the result

The highest-scoring valid rewrite is selected, with the first kept on ties. Its text, report, and PDF correspond; attempt scores remain in chronological order.

PDF layout preservation is best-effort. A verified in-place rewrite is preferred; otherwise, a verified full-text reflow is attempted. The PDF is unavailable if neither succeeds.
