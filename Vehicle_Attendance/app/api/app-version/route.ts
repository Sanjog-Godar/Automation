import { NextResponse } from 'next/server';

export async function GET() {
  const versionData = {
    "version": "1.3.1",
    "buildNumber": 6,
    "releaseDate": "2026-11-29",
    "apkUrl": "https://vehiclemgmt.vercel.app/bolero-attendance.apk",
    "releaseNotes": "Auto-check updates on app resume without needing to log out",
    "releaseNotesNe": "सुधारहरू र नयाँ सुविधाहरू (v1.3.1)"
};

  return NextResponse.json(versionData, {
    headers: {
      'Cache-Control': 'no-store, max-age=0',
    },
  });
}
