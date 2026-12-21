import { useAdminUsers } from "../../api/admin";
import { LoadingLines } from "../../components/Loading";
import { describeError } from "../../lib/errors";

function when(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "Never";
}

/** Admin dashboard: who has an account and when they last signed in. Read-only. */
export function AdminUsers() {
  const { data, isPending, error, refetch } = useAdminUsers(true);

  return (
    <section className="library" aria-labelledby="admin-title">
      <header className="library-head">
        <h1 id="admin-title">Users</h1>
        <button
          type="button"
          className="button pill"
          onClick={() => void refetch()}
        >
          Refresh
        </button>
      </header>
      {isPending ? (
        <LoadingLines label="Loading users…" lines={4} />
      ) : error ? (
        <p className="page-note" role="alert">
          {describeError(error).message}
        </p>
      ) : (
        <>
          <p className="hint">
            {data.signed_in_ever} of {data.total} accounts have signed in.
          </p>
          <div className="admin-table-wrap">
            <table className="admin-table">
              <thead>
                <tr>
                  <th scope="col">Name</th>
                  <th scope="col">Email</th>
                  <th scope="col">Signs in with</th>
                  <th scope="col">Joined</th>
                  <th scope="col">Last sign-in</th>
                </tr>
              </thead>
              <tbody>
                {data.users.map((user) => (
                  <tr key={user.id}>
                    <td>{user.name || "—"}</td>
                    <td>{user.email}</td>
                    <td>{user.signs_in_with.join(", ")}</td>
                    <td>{when(user.created_at)}</td>
                    <td>{when(user.last_login_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
