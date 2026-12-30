#!/usr/bin/env python3
"""Shared application foundation: role policy, authorization across roles, and the two industries it
is configured for. Handlers run in-process over node:sqlite (tests/portal_probe.js). Nothing is
served, built or rendered; runtime behaviour is checked by scripts/check_portal.py on a lab host."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import access_spec  # noqa: E402
import compose_app  # noqa: E402
import new_lab  # noqa: E402
import plan_app  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "foundation"
PORTAL = ROOT / "assets" / "portal" / "src" / "portal"
RETAIL = json.loads((FIXTURES / "retail.access.json").read_text(encoding="utf-8"))


def node(script: str, *args: str):
    """Run a JavaScript snippet with `probe`, `portal(name)` and `args` in scope; return its JSON."""
    head = textwrap.dedent(f"""
        const probe = require({json.dumps(str(ROOT / "tests" / "portal_probe.js"))});
        const args = process.argv.slice(1);
    """)
    result = subprocess.run(["node", "--no-warnings", "-e", head + textwrap.dedent(script), "--", *args],
                            capture_output=True, text=True, env={**os.environ, "NODE_OPTIONS": ""}, timeout=60)
    if result.returncode:
        raise AssertionError(result.stderr)
    return json.loads(result.stdout)


def northgate(tmp: Path) -> Path:
    lab = tmp / "northgate-lab"
    new_lab.generate(lab, "V04", "banking", "easy", tier="standard", seed=7)
    subprocess.run(["node", str(ROOT / "assets/chassis/bin/select-variant.js"), str(lab / "src/slots"), "secure"],
                   check=True, capture_output=True)
    return lab / "src" / "app.js"


def retail(tmp: Path) -> Path:
    """A composed retail application with the foundation installed beside it."""
    plan = json.loads((FIXTURES / "retail.plan.json").read_text(encoding="utf-8"))
    spec = tmp / "spec.json"
    spec.write_text(json.dumps({**plan_app.expand_spec(plan["spec"]), "presentation": plan_app.PLACEHOLDER_PRESENTATION}),
                    encoding="utf-8")
    out = compose_app.compose(spec, tmp / "retail")
    shutil.copytree(PORTAL, out / "src" / "portal")
    return out / "src" / "app.js"


POLICY = """
    const { createPolicy } = require(args[0]);
    const roles = JSON.parse(args[1]);
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class PolicyTests(unittest.TestCase):
    def policy(self, body: str, roles=None):
        return node(POLICY + body, str(PORTAL / "roles.js"), json.dumps(roles or RETAIL["roles"]))

    def refused(self, mutate) -> str:
        roles = copy.deepcopy(RETAIL["roles"])
        mutate(roles)
        return self.policy("""
            let message = '';
            try { createPolicy(roles); } catch (error) { message = error.message; }
            process.stdout.write(JSON.stringify(message));
        """, roles)

    def test_grants_only_what_a_role_declares(self):
        got = self.policy("""
            const p = createPolicy(roles);
            process.stdout.write(JSON.stringify({
              agent: p.can('agent', 'support.reply'), auditorReply: p.can('auditor', 'support.reply'),
              customer: p.can('owner', 'support.read'), manage: p.rolesWith('users.manage'),
              self: p.rolesWith('session.self'), own: p.rolesWith('customer.self'), staff: p.staffRoles(),
              unknown: ['member', '__proto__', 'constructor', undefined].map((r) => p.can(r, 'session.self')),
            }));
        """)
        self.assertTrue(got["agent"])
        self.assertFalse(got["auditorReply"])
        self.assertFalse(got["customer"])
        self.assertEqual(got["manage"], ["admin"])
        self.assertEqual(got["self"], ["owner", "agent", "admin", "auditor"])
        self.assertEqual(got["own"], ["owner"])
        self.assertEqual(got["staff"], ["agent", "admin", "auditor"])
        self.assertEqual(got["unknown"], [False] * 4)

    def test_an_unknown_permission_is_an_error_rather_than_a_silent_grant(self):
        got = self.policy("""
            let failed = false;
            try { createPolicy(roles).rolesWith('users.mange'); } catch (error) { failed = true; }
            process.stdout.write(JSON.stringify(failed));
        """)
        self.assertTrue(got)

    def test_refuses_unsafe_configurations(self):
        self.assertIn("staff permission", self.refused(lambda r: r[0]["permissions"].append("users.manage")))
        self.assertIn("unknown permission", self.refused(lambda r: r[1]["permissions"].append("everything")))
        self.assertIn("customer role", self.refused(lambda r: r[0].update(name="buyer")))
        self.assertIn("customer role", self.refused(lambda r: r[1].update(kind="customer", permissions=[])))
        self.assertIn("role name", self.refused(lambda r: r[1].update(name="public")))
        self.assertIn("twice", self.refused(lambda r: r[1].update(name="admin")))
        self.assertIn("users.manage", self.refused(lambda r: r[2]["permissions"].remove("users.manage")))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class NorthgateCompatibilityTests(unittest.TestCase):
    def test_access_navigation_staff_and_schema_are_what_they_were(self):
        """The fixture was captured from e27d2f0, before the foundation was separated."""
        expected = json.loads((FIXTURES / "northgate-access.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            got = node("""
                const app = require(args[0]);
                process.stdout.write(JSON.stringify(probe.matrix(app, ['owner', 'officer', 'admin'],
                  { slots: probe.slotsOf(args[0]) })));
            """, str(northgate(Path(tmp))))
        for key in ("access", "nav", "staff"):
            self.assertEqual(got[key], expected[key], key)
        self.assertEqual(sorted(got["schema"]), sorted(expected["schema"]))

    def test_banking_logic_is_not_in_the_shared_modules(self):
        shared = ["foundation.js", "roles.js", "identity.js", "admin.js", "support.js", "lib.js", "schema.js"]
        banking = ("transfer", "payee", "ledger", "account_id", "balance_cents", "frozen", "officer", "northgate")
        for name in shared:
            text = (PORTAL / name).read_text(encoding="utf-8").lower()
            self.assertEqual([word for word in banking if word in text], [], name)


# Set up a probe for either industry: `users` maps a role to the first account holding it.
BOOT = """
    const app = require(args[0]);
    const access = args[1] ? JSON.parse(args[1]) : null;
    const wrapped = access ? require(args[2]).configured(access)(app) : app;
    const p = probe.boot(wrapped, { slots: probe.slotsOf(args[0]) });
    const users = {};
    for (const row of p.db.prepare('SELECT role FROM users GROUP BY role').all()) users[row.role] = p.userId('role = ?', row.role);
    const customer = (email) => {
      const orgId = probe.createOrg(p.db, email);
      const id = probe.createUser(p.db, { orgId, email, role: 'owner' });
      p.request('GET', '/security', { as: id });   // the first request creates the portal record
      return { id, orgId };
    };
    const role = (id) => p.db.prepare('SELECT role FROM users WHERE id = ?').get(id).role;
    const post = (path, as, body = {}) => p.request('POST', path, { as, body: { _csrf: 'probe-token', ...body } });
    const code = (out) => out.status;
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class RetailFoundationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = str(retail(Path(cls.tmp.name)))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_js(self, body: str):
        return node(BOOT + body, self.app, json.dumps(RETAIL), str(Path(self.app).parent / "portal" / "foundation.js"))

    def test_the_fixture_is_a_valid_declaration(self):
        self.assertEqual(access_spec.validate({k: v for k, v in RETAIL.items() if k not in ("organisation", "staff")}), [])

    def test_configured_roles_reach_only_their_pages(self):
        got = self.run_js("""
            const c = customer('buyer@example.com');
            const see = {};
            for (const path of ['/admin/users', '/admin/audit', '/staff/support', '/support', '/dashboard', '/cart', '/staff']) {
              see[path] = {};
              for (const [name, id] of Object.entries({ ...users, anonymous: undefined, owner: c.id })) {
                see[path][name] = probe.describe(p.request('GET', path, { as: id }));
              }
            }
            process.stdout.write(JSON.stringify({ see, nav: p.request('GET', '/security', { as: users.auditor }).locals.portal }));
        """)
        see = got["see"]
        allowed = {
            "/admin/users": {"admin"},
            "/admin/audit": {"admin", "auditor"},
            "/staff/support": {"agent", "admin", "auditor"},
            "/support": {"owner"},
            "/cart": {"owner"},
        }
        for path, roles in allowed.items():
            for name, outcome in see[path].items():
                if name in roles:
                    self.assertTrue(outcome.startswith("200"), f"{name} {path}: {outcome}")
                else:
                    self.assertIn(outcome.split()[0], ("302", "404"), f"{name} {path}: {outcome}")
        self.assertEqual(see["/dashboard"]["agent"], "302 /staff/support")
        self.assertEqual(see["/dashboard"]["admin"], "302 /admin/users")
        self.assertEqual(see["/dashboard"]["auditor"], "302 /admin/audit")
        self.assertNotIn("200", " ".join(see["/staff"].values()))  # banking's approval queue is not here
        self.assertEqual(got["nav"]["roleLabel"], "Auditor")

    def test_writes_are_refused_across_roles_and_tenants(self):
        got = self.run_js("""
            const a = customer('a@example.com');
            const b = customer('b@example.com');
            post('/support', a.id, { subject: 'Where is my order', body: 'Synthetic question' });
            const id = p.db.prepare('SELECT id FROM cases WHERE org_id = ?').get(a.orgId).id;
            const status = () => p.db.prepare('SELECT status FROM cases WHERE id = ?').get(id).status;
            const messages = () => p.db.prepare('SELECT COUNT(*) AS n FROM messages WHERE case_id = ?').get(id).n;
            const out = {
              otherCustomer: code(p.request('GET', '/support/' + id, { as: b.id })),
              otherReply: code(post('/support/' + id + '/reply', b.id, { body: 'mine now' })),
              auditorReply: code(post('/staff/support/' + id + '/reply', users.auditor, { body: 'x' })),
              auditorClose: code(post('/staff/support/' + id + '/close', users.auditor)),
              adminReply: code(post('/staff/support/' + id + '/reply', users.admin, { body: 'x' })),
              customerAsStaff: code(post('/staff/support/' + id + '/close', a.id)),
              auditorSuspend: code(post('/admin/users/' + a.id + '/suspend', users.auditor)),
              agentSuspend: code(post('/admin/users/' + a.id + '/suspend', users.agent)),
              noToken: code(p.request('POST', '/admin/users/' + a.id + '/suspend', { as: users.admin })),
              afterRefusals: [status(), messages()],
              agentReply: code(post('/staff/support/' + id + '/reply', users.agent, { body: 'On its way' })),
              agentClose: code(post('/staff/support/' + id + '/close', users.agent)),
              after: [status(), messages()],
            };
            process.stdout.write(JSON.stringify(out));
        """)
        self.assertEqual({k: got[k] for k in ("otherCustomer", "otherReply", "auditorReply", "auditorClose",
                                              "adminReply", "customerAsStaff", "auditorSuspend", "agentSuspend")},
                         dict.fromkeys(("otherCustomer", "otherReply", "auditorReply", "auditorClose",
                                        "adminReply", "customerAsStaff", "auditorSuspend", "agentSuspend"), 404))
        self.assertEqual(got["noToken"], 403)
        self.assertEqual(got["afterRefusals"], ["open", 1])
        self.assertEqual((got["agentReply"], got["agentClose"]), (302, 302))
        self.assertEqual(got["after"], ["closed", 2])

    def test_administration_cannot_create_or_promote_past_the_role_boundary(self):
        got = self.run_js("""
            const c = customer('c@example.com');
            const out = {
              makeCustomerStaff: code(post('/admin/users/' + c.id + '/role', users.admin, { role: 'admin' })),
              makeStaffCustomer: code(post('/admin/users/' + users.agent + '/role', users.admin, { role: 'owner' })),
              unknownRole: code(post('/admin/users/' + users.agent + '/role', users.admin, { role: 'root' })),
              ownAccount: code(post('/admin/users/' + users.admin + '/suspend', users.admin)),
              staffSecondFactor: code(post('/admin/users/' + users.agent + '/reset-mfa', users.admin)),
              roles: [role(c.id), role(users.agent)],
              promote: code(post('/admin/users/' + users.agent + '/role', users.admin, { role: 'auditor' })),
              promoted: role(users.agent),
              audit: p.db.prepare('SELECT role, action FROM audit ORDER BY id DESC LIMIT 1').get(),
              appendOnly: (() => { try { p.db.exec('DELETE FROM audit'); return false; } catch (e) { return true; } })(),
            };
            // The session now carries the new role on its next request.
            out.afterDemotion = code(post('/staff/support/1/reply', users.agent, { body: 'x' }));
            post('/admin/users/' + c.id + '/suspend', users.admin);
            out.suspended = probe.describe(p.request('GET', '/support', { as: c.id }));
            process.stdout.write(JSON.stringify(out));
        """)
        for key in ("makeCustomerStaff", "makeStaffCustomer", "unknownRole", "ownAccount", "staffSecondFactor"):
            self.assertEqual(got[key], 404, key)
        self.assertEqual(got["roles"], ["owner", "agent"])
        self.assertEqual((got["promote"], got["promoted"]), (302, "auditor"))
        self.assertEqual(got["audit"], {"role": "admin", "action": "role user"})
        self.assertTrue(got["appendOnly"])
        self.assertEqual(got["afterDemotion"], 404)
        self.assertEqual(got["suspended"], "302 /login")


@unittest.skipUnless(shutil.which("node"), "node not installed")
class NorthgateAuthorizationTests(unittest.TestCase):
    def test_banking_decisions_stay_with_the_officer(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = node(BOOT + """
                const c = customer('d@example.com');
                p.db.prepare("INSERT INTO accounts (org_id, name, kind, number, balance_cents) VALUES (?, 'Main', 'current', '0001', 9000000)").run(c.orgId);
                const account = p.db.prepare('SELECT id FROM accounts WHERE org_id = ?').get(c.orgId).id;
                const payee = p.db.prepare("INSERT INTO payees (org_id, name, bank, account_number) VALUES (?, 'Kite Supplies', 'Synthetic Bank', '0002')").run(c.orgId).lastInsertRowid;
                const id = Number(p.db.prepare("INSERT INTO transfers (org_id, account_id, payee_id, amount_cents, memo, status, created_at) VALUES (?, ?, ?, 2000000, 'r', 'awaiting approval', '2026-01-01')").run(c.orgId, account, payee).lastInsertRowid);
                const status = () => p.db.prepare('SELECT status FROM transfers WHERE id = ?').get(id).status;
                const out = {
                  self: code(post('/staff/transfers/' + id + '/approve', c.id)),
                  admin: code(post('/staff/transfers/' + id + '/approve', users.admin)),
                  adminFreeze: code(post('/staff/customers/' + c.orgId + '/freeze', users.admin, { reason: 'x' })),
                  officerAudit: code(p.request('GET', '/admin/audit', { as: users.officer })),
                  before: status(),
                  officer: code(post('/staff/transfers/' + id + '/approve', users.officer)),
                  after: status(),
                };
                process.stdout.write(JSON.stringify(out));
            """, str(northgate(Path(tmp))))
        self.assertEqual([got[k] for k in ("self", "admin", "adminFreeze", "officerAudit")], [404] * 4)
        self.assertEqual((got["before"], got["officer"], got["after"]), ("awaiting approval", 302, "settled"))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ViewContractTests(unittest.TestCase):
    """Templates are not rendered here (ejs ships in the chassis image)."""

    def test_template_scriptlets_parse(self):
        views = [str(p) for base in ("views", "portal/views") for p in (PORTAL.parent / base).rglob("*.ejs")]
        broken = node("""
            const fs = require('fs');
            const broken = [];
            for (const file of args) {
              const js = [...fs.readFileSync(file, 'utf8').matchAll(/<%([-=]?)([\\s\\S]*?)-?%>/g)]
                .map(([, kind, body]) => (kind ? 'void (' + body + ');' : body)).join('\\n');
              try { new Function(js); } catch (error) { broken.push(file + ': ' + error.message); }
            }
            process.stdout.write(JSON.stringify(broken));
        """, *views)
        self.assertGreater(len(views), 20)
        self.assertEqual(broken, [])

    def test_routes_give_the_views_what_they_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = node(BOOT + """
                const c = customer('e@example.com');
                post('/support', c.id, { subject: 's', body: 'b' });
                const id = p.db.prepare('SELECT id FROM cases WHERE org_id = ?').get(c.orgId).id;
                const data = (path, as) => p.request('GET', path, { as }).data;
                const before = data('/support', c.id).notice;
                post('/staff/customers/' + c.orgId + '/freeze', users.officer, { reason: 'Card check' });
                const seen = (as) => p.request('GET', '/security', { as }).locals.portal;
                process.stdout.write(JSON.stringify({
                  notice: [before, data('/support', c.id).notice],
                  reason: data('/onboarding', c.id).emailReason,
                  write: [data('/support/' + id, c.id).canWrite, data('/staff/support/' + id, users.officer).canWrite,
                          data('/staff/support/' + id, users.admin).canWrite],
                  staffRoles: data('/admin/users', users.admin).staffRoles,
                  decide: [seen(users.officer).can('transfers.decide'), seen(users.admin).can('transfers.decide'),
                           seen(users.officer).can('customers.freeze'), seen(users.admin).can('customers.freeze')],
                  labels: [users.officer, users.admin, c.id].map((as) => seen(as).roleLabel),
                }));
            """, str(northgate(Path(tmp))))
        self.assertEqual(got["notice"], ["", "Payments are frozen: Card check"])
        self.assertEqual(got["reason"], "Required before a transfer of $10,000 or more.")
        self.assertEqual(got["write"], [True, True, False])
        self.assertEqual(got["staffRoles"], ["officer", "admin"])
        self.assertEqual(got["decide"], [True, False, True, False])
        self.assertEqual(got["labels"], ["Operations officer", "Administrator", "Customer"])


class AccessSpecificationTests(unittest.TestCase):
    def declared(self, **change) -> list[str]:
        spec = {k: copy.deepcopy(v) for k, v in RETAIL.items() if k not in ("organisation", "staff")}
        spec.update(change)
        return access_spec.validate(spec)

    def test_a_specification_without_these_fields_is_unaffected(self):
        plan = json.loads((FIXTURES / "retail.plan.json").read_text(encoding="utf-8"))
        self.assertEqual(access_spec.validate(plan["spec"]), [])
        self.assertEqual(access_spec.declared(plan["spec"]), [])
        self.assertEqual(plan_app.validate_plan(plan_app.expand_spec(plan["spec"]), compose_app.load_registry()), [])

    def test_approvals_need_two_declared_and_different_roles(self):
        approval = {"id": "refund", "subject": "Refund over the limit", "requester": "agent", "approver": "admin"}
        self.assertEqual(self.declared(approvals=[approval]), [])
        self.assertIn("different", " ".join(self.declared(approvals=[{**approval, "approver": "agent"}])))
        self.assertIn("not a declared role", " ".join(self.declared(approvals=[{**approval, "approver": "boss"}])))

    def test_unsafe_or_unbacked_declarations_are_refused(self):
        roles = copy.deepcopy(RETAIL["roles"])
        roles[0]["permissions"] = ["audit.read"]
        for change, expect in (
            ({"roles": roles}, "staff permission"),
            ({"roles": RETAIL["roles"][1:]}, "customer role"),
            ({"roles": "admin"}, "roles must be"),
            ({"authorization": {"tenant_isolation": False, "route_roles": True}}, "tenant_isolation"),
            ({"authentication": ["sso"]}, "sso"),
            ({"administration": ["role-editor"]}, "role-editor"),
            ({"audit": {"events": ["sign-in-failures"]}}, "sign-in-failures"),
        ):
            self.assertIn(expect, " ".join(self.declared(**change)), expect)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_python_and_the_portal_agree_on_which_role_sets_are_safe(self):
        def change(index, **values):
            roles = copy.deepcopy(RETAIL["roles"])
            roles[index].update(values)
            return roles

        cases = [
            RETAIL["roles"], RETAIL["roles"][1:], RETAIL["roles"][:2],
            change(0, permissions=["users.manage"]), change(0, name="buyer"), change(1, name="public"),
            change(1, name="admin"), change(1, name="Agent"), change(1, name="__proto__"), change(1, label=""),
            change(1, kind="robot"), change(1, permissions=["everything"]), change(1, permissions="support.read"),
            change(1, kind="customer", permissions=[]),
        ]
        portal = node("""
            const { createPolicy } = require(args[0]);
            process.stdout.write(JSON.stringify(JSON.parse(args[1]).map((roles) => {
              try { createPolicy(roles); return true; } catch (error) { return false; }
            })));
        """, str(PORTAL / "roles.js"), json.dumps(cases))
        self.assertEqual([not access_spec.validate({"roles": roles}) for roles in cases], portal)

    def test_planner_validation_reports_access_errors_and_context_describes_the_fields(self):
        plan = json.loads((FIXTURES / "retail.plan.json").read_text(encoding="utf-8"))
        spec = {**plan_app.expand_spec(plan["spec"]), "audit": {"events": ["keystrokes"]}}
        self.assertIn("keystrokes", " ".join(plan_app.validate_plan(spec, compose_app.load_registry())))
        context = plan_app.planner_context(compose_app.load_registry())
        self.assertEqual(sorted(context["access"]["permissions"]["staff"]),
                         ["audit.read", "support.read", "support.reply", "users.manage"])

    def test_the_planner_is_asked_for_these_fields_only_on_request(self):
        context = plan_app.planner_context(compose_app.load_registry())
        requirement = "A shop where staff answer support questions."
        usual = plan_app._prompt(requirement, context, [], None)
        asked = plan_app._prompt(requirement, context, [], None, access=True)
        self.assertNotIn("tenant_isolation", usual)
        self.assertIn("tenant_isolation", asked)
        with tempfile.TemporaryDirectory() as tmp:  # nothing built from such a plan could apply them
            argv = ["--requirement", requirement, "--out", tmp + "/p", "--compose", tmp + "/c", "--access",
                    "--agent-cmd", "false"]
            self.assertEqual(plan_app.main(argv), 2)
            self.assertFalse(Path(tmp, "p").exists())

    def test_composition_refuses_what_it_would_otherwise_drop(self):
        plan = json.loads((FIXTURES / "retail.plan.json").read_text(encoding="utf-8"))
        spec = {**plan_app.expand_spec(plan["spec"]), "roles": RETAIL["roles"]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec.json"
            path.write_text(json.dumps(spec), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "roles"):
                compose_app.compose(path, Path(tmp) / "out")
            self.assertFalse((Path(tmp) / "out").exists())


if __name__ == "__main__":
    unittest.main()
