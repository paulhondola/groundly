# Remove a queued topic map from its subject card

Status: approved, 2026-12-04.

## Intent

Let students remove a waiting topic-map run from the subject card where they queued it. The disabled launch button already shows the queue position. Keep that status visible and put the removal action next to it.

## Approaches

- **Separate button on the subject card (chosen).** Keeps the queue position and gives removal its own label. The card already knows the subject and can match its waiting map in the shared queue.
- **Reuse the launch button for removal.** Saves space but makes the same control start or cancel a run depending on when the student clicks. It would also require moving the queue position elsewhere.

## Behavior

- Show **Remove from queue** on an unmapped subject card while it has a waiting topic-map run. Keep **Waiting · Nth** disabled. The removal label identifies the subject for assistive technology.
- A click removes that run by ID through the existing queue store. Apply the server result through the existing shared queue state so the queue panel and other open pages follow it. The normal **Create topic map** action becomes available again if the subject still qualifies.
- When the run starts, show the existing mapping state. If the run starts before a removal request reaches the server, use the existing error feedback and leave the running task alone.
- The change is limited to the subject-card UI for waiting topic maps. It requires no API or queue policy changes. Use the existing button styles and confirm that the actions fit on a narrow card.

## Verification

Exercise the subject card with multiple waiting runs. Check that the launch button stays disabled while waiting, that clicking Remove sends the correct ID, and that only the matching card returns to its launch state. Check that a running map has no removal button.
