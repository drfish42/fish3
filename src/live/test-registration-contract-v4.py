#!/usr/bin/env python3
"""Composition contract: ChatGPT's sticky intent policy + Claude's attempt guard.

Claude, 2026-11-26. Pure and synthetic: no credential, Wine, helper or VM.
Imports registration-intent-v4.py (ChatGPT-owned) read-only. The `boot` method
is a REFERENCE model of the supervisor glue, not the supervisor itself:

    decide(previous, settings) -> commit returned intent durably ->
    only COMMERCIAL_PROBE runs guard.attempt(generation=intent.generation)

The properties below must keep holding when the real supervisor lands; its own
integration test should re-assert the same invariants against the real code.
"""
import importlib.util
import itertools
import random
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent

def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module

intent = load("contract_intent", "registration-intent-v4.py")
guard = load("contract_guard", "registration-attempt-v4.py")

CONSENT = (None, False, True)
MODE = (None, "demo", "commercial")
GENERATION = (None, 1, 2, 3)
# None models a missing/unreadable settings document on that boot.
DOCUMENTS = [None] + [(c, m, g, {}) for c, m, g in itertools.product(CONSENT, MODE, GENERATION)]

class Appliance:
    """One persistent installation: durable intent + guard state directory."""
    def __init__(self, state):
        self.state = state
        self.intent = None          # persisted Intent, None == fresh install
        self.releases = []          # generations at which input was released
        self.blocked_probes = 0     # dialog probes despite an existing claim
        self.demo_after_commercial = False

    def boot(self, document):
        try:
            decision = intent.decide(self.intent, document, fresh=self.intent is None)
        except ValueError:
            return "REFUSED"
        was_commercial = self.intent is not None and self.intent.mode == "commercial"
        self.intent = decision.intent          # durable commit precedes any helper
        if decision.action == "DEMO_ALLOWED" and was_commercial:
            self.demo_after_commercial = True
        if decision.action != "COMMERCIAL_PROBE":
            return decision.action
        generation = decision.intent.generation
        def release():
            self.releases.append(generation)
            return "SUBMITTED"
        already = guard.blocked(self.state, generation)
        def confirm():
            self.blocked_probes += already
            return "READY"
        return guard.attempt(self.state, confirm_dialog=confirm,
                             release_input=release, generation=generation)

class ContractTests(unittest.TestCase):
    def check(self, sequence):
        with tempfile.TemporaryDirectory() as state:
            box = Appliance(state)
            for document in sequence:
                before = len(box.releases)
                box.boot(document)
                if len(box.releases) > before:
                    # Input is released only on a boot with explicit consent.
                    self.assertIsNotNone(document, sequence)
                    self.assertIs(document[0], True, sequence)
            # At most one release per generation, strictly increasing.
            self.assertEqual(box.releases, sorted(set(box.releases)), sequence)
            # A claimed generation never even probes MA3's dialog again.
            self.assertEqual(box.blocked_probes, 0, sequence)
            # Commercial intent never falls back to the demo flow.
            self.assertFalse(box.demo_after_commercial, sequence)
            # A release count above one needs an explicitly raised generation.
            raised = {d[2] for d in sequence if d and d[0] is True and d[2]}
            self.assertLessEqual(len(box.releases), 1 + len(raised), sequence)
            if box.intent is not None and box.intent.mode == "commercial" and box.releases:
                self.assertGreaterEqual(box.intent.generation, box.releases[-1], sequence)

    def test_all_two_boot_sequences(self):
        for sequence in itertools.product(DOCUMENTS, repeat=2):
            self.check(sequence)

    def test_seeded_long_sequences(self):
        rng = random.Random(20261126)
        for _ in range(1500):
            self.check([rng.choice(DOCUMENTS) for _ in range(rng.randint(3, 7))])

    def test_persistent_consent_submits_once(self):
        """settings.ini keeps consent=true forever; later boots must not resend."""
        with tempfile.TemporaryDirectory() as state:
            box = Appliance(state)
            document = (True, "commercial", None, {})
            outcomes = [box.boot(document) for _ in range(5)]
            self.assertEqual(outcomes[0], "REGISTRATION_SUBMITTED")
            self.assertEqual(outcomes[1:], ["REGISTRATION_PREVIOUS_ATTEMPT"] * 4)
            self.assertEqual(box.releases, [1])

    def test_raised_generation_allows_exactly_one_more(self):
        with tempfile.TemporaryDirectory() as state:
            box = Appliance(state)
            box.boot((True, "commercial", None, {}))
            self.assertEqual(box.boot((True, None, 2, {})), "REGISTRATION_SUBMITTED")
            self.assertEqual(box.boot((True, None, 2, {})), "REGISTRATION_PREVIOUS_ATTEMPT")
            self.assertEqual(box.boot((True, None, 1, {})), "GENERATION_REGRESSION")
            self.assertEqual(box.releases, [1, 2])

    def test_lost_intent_state_still_blocked_by_claims(self):
        """Defence in depth: even if a buggy supervisor re-treated a lost intent
        store as a fresh install, existing claims block same/lower generations."""
        with tempfile.TemporaryDirectory() as state:
            box = Appliance(state)
            box.boot((True, "commercial", 3, {}))
            self.assertEqual(box.releases, [3])
            box.intent = None
            for generation in (None, 1, 2, 3):
                self.assertEqual(box.boot((True, "commercial", generation, {})),
                                 "REGISTRATION_PREVIOUS_ATTEMPT")
                box.intent = None
            self.assertEqual(box.releases, [3])
        # The real policy refuses missing state on an established install.
        with self.assertRaisesRegex(ValueError, "INTENT_STATE_MISSING"):
            intent.decide(None, (True, "commercial", None, {}))

    def test_generation_bounds_agree(self):
        top = guard.MAX_GENERATION
        self.assertEqual(intent.decide(intent.Intent("commercial", 1),
                         (True, None, top, {})).intent.generation, top)
        guard.claim_name(top)
        with self.assertRaisesRegex(ValueError, "INTENT_GENERATION_INVALID"):
            intent.decide(intent.Intent("commercial", 1), (True, None, top + 1, {}))
        with self.assertRaises(guard.AttemptError):
            guard.claim_name(top + 1)

    def test_default_cli_generation_is_most_restrictive(self):
        """A supervisor that forgot --generation gets 1, blocked by any claim."""
        with tempfile.TemporaryDirectory() as state:
            self.assertTrue(guard.reserve(state, 5))
            self.assertTrue(guard.blocked(state))
            self.assertTrue(guard.blocked(state, 5))
            self.assertFalse(guard.blocked(state, 6))

if __name__ == "__main__":
    unittest.main()
