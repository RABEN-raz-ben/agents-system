# browser-qa
Version: 1
Description: Exercise a candidate interface in the isolated browser and check the user's observable journey.

Turn the requested journey into ordered browser actions before implementation. For an interactive form, enter synthetic input, submit, and assert an observable success or validation error. For persistence, navigate again and assert the saved value. Use selectors tied to specific controls, and exact text for distinct states. Include narrow and wide viewports. Check RTL and accessible labels when required. Keep all actions local to the isolated candidate.

Freeze the assertions before repair. Diagnose failures from the viewport, failed action and console or network counts. Rerun the same journey after a change. Tie screenshots and assertions to the verified source revision. Report a missing browser or unsupported assertion explicitly. A screenshot or build alone cannot establish functional behavior.
