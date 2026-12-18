import { usePathname, useRouter } from 'next/navigation';

export function Nav() {
  const router = useRouter();
  const pathname = usePathname();
  const isAdmin = pathname.startsWith('/admin');
  return (
    <button onClick={() => router.push('/login')} disabled={isAdmin}>
      Sign in
    </button>
  );
}
