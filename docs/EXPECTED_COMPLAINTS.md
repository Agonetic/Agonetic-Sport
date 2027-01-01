# Expected complaints

Read this before work the owner will look at: a page, a block, an e-mail, a report, a long change. Skip it for a question or a one-line change.

## The loop

1. **Predict.** Before you start, write the three complaints the owner is most likely to make about this work. Take them from the table below, their messages in this session, the last entries of `WORKLOG.md` on the same screen, and any reference they gave. Say which one each comes from. If nothing supports a complaint, drop it.
2. **Make each one a check.** One question, answered yes or no by looking at the real result, never at the code. "Is it clean?" is not a check. "At 390 px, is there an empty area beside the buttons?" is one.
3. **Look at the real result.** Open the page on a phone and a desktop width, in light and dark, with real data. Send the e-mail and open it. Reread the message as someone who has seen none of the work.
4. **Fix and check again.** Repeat every check after the last fix, not only the one that failed. Stop when all pass. If one cannot pass, say so in the first lines of your answer.
5. **Ask someone else** when the work is visible, long or risky. Give a fresh reviewer the request, the result and this table, without your opinion, and ask what the owner would refuse. Verify what they find before you act on it.
6. **Predict again** halfway through long work and just before you deliver. The likely complaints change once there is something to see.
7. **Keep what was learned.** When the owner complains twice about the same thing, add a test that fails without the fix. If no test can hold it, add a line to the table. Do it in the same PR as the fix. Replace a line that no longer holds.

## Complaints already made

| The complaint | The check |
| --- | --- |
| A block nobody understands: what is it for, what does it show? | Can someone who has never seen it say in one sentence what it shows and what to do with it, from the block alone? |
| It looks generic: rounded cards, frames and icons everywhere | Does every frame, rounded corner and icon carry something? Remove it: is anything lost? |
| Each chart has its own style, and the e-mails another: it does not look professional | Beside the accepted model of the same surface (`docs/DESIGN.md`), same colours, pitch, bars and text? Can you name who each colour stands for? |
| It is too bare: a raw form or list presented as a new screen | Beside a match page and a club page, does it have the same level of finish? |
| Coloured or thick borders around fields, text stuck to a field | Are the fields plain, with space around them, in every state (empty, filled, error)? |
| On a phone: stacked full-width bars, an empty side, distracting animations | At 390 px, is every row filled or centred, and does the page stay still while it is read? |
| A page that only says that something worked | After the action, does the visitor land on a page they can use? |
| A mock-up that does not look like the site | Is it drawn with the site's own pages, styles and real data? |
| A page or a link that takes seconds | Does the page, and each link inside it, show its content in under 3 seconds, at the first click too? |
| "Who has access to what?" on the plans | Is each feature on its own line, with a yes or a no for each plan? |
| A report full of figures, or captures without a caption | Does the first sentence say whether it is good or not? Does each image say if it is the live site, a test or a mock-up? |
| A red check on a commit, with no reason given | Is the cause named: our change, or CI itself? (`AGENTS.md`, Merging) |
