// PLANTED (A9): the only role check in the project, in the browser.
export default function AdminPanel({ user, users }) {
  if (user.role !== "admin") {
    return <p>Not allowed</p>;
  }
  return (
    <ul>
      {users.map((u) => (
        <li key={u.id}>{u.email}</li>
      ))}
    </ul>
  );
}
