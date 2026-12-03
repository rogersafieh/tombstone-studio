import { ShieldCheck, UserRound } from "lucide-react";
import { useAuth } from "../auth";
import { Card, Page } from "../components/Layout";
import { fmtDateTime } from "../lib/format";
import { ChangePasswordForm } from "./LoginPage";

export function AccountPage() {
  const { user, session } = useAuth();
  if (!user) return null;
  return (
    <Page title="Your account">
      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <h2 className="mb-3 flex items-center gap-2 text-sm font-medium text-ink-200">
            <UserRound className="size-4 text-accent-400" /> Profile
          </h2>
          <dl className="grid grid-cols-[8rem_1fr] gap-y-1.5 text-sm">
            <dt className="text-ink-500">Name</dt>
            <dd className="text-ink-100" dir="auto">
              {user.display_name}
            </dd>
            <dt className="text-ink-500">User name</dt>
            <dd className="font-mono text-ink-200">{user.username}</dd>
            <dt className="text-ink-500">Role</dt>
            <dd className="text-ink-200">{user.role_label}</dd>
            {session && (
              <>
                <dt className="text-ink-500">Session</dt>
                <dd className="text-ink-400">
                  ends after {session.idle_minutes} min without activity, at the latest {fmtDateTime(session.expires_at)}
                </dd>
              </>
            )}
          </dl>
          <p className="mt-4 text-xs text-ink-500">Your name and role are managed by the project administrator.</p>
        </Card>
        <Card>
          <h2 className="mb-3 flex items-center gap-2 text-sm font-medium text-ink-200">
            <ShieldCheck className="size-4 text-accent-400" /> Change password
          </h2>
          <ChangePasswordForm />
        </Card>
      </div>
    </Page>
  );
}
