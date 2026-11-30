import E021Mock from '../../../../components/rlgym/mock/E021Mock';

// UX mock route for the owner's E-021 / E-020 review: fixed sample data, no API calls. Branch ux-mock-e021 only.
export default async function Page({ params }: { params: Promise<{ screen?: string[] }> }) {
  const { screen } = await params;
  return <E021Mock screen={screen?.[0] ?? 'instructions'} />;
}
