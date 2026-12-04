// The beats page is parked: no screen leads here. A saved link or a reload lands on the Script step instead, before the
// page mounts or fetches anything.
import { redirect } from '@sveltejs/kit';
import { isProjectId } from '$lib/api/client';
import type { PageLoad } from './$types';

export const load: PageLoad = ({ params }) => {
  redirect(307, isProjectId(params.id) ? `/projects/${params.id}` : '/');
};
