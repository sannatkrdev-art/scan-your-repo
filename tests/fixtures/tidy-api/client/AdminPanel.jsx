// The UI hides the panel for non-admins; the server enforces it with requireRole("admin").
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
