import { NextResponse } from 'next/server';

export async function GET() {
  const versionData = {
    "version": "1.3.0",
    "buildNumber": 5,
    "releaseDate": "2026-11-29",
    "apkUrl": "https://vehiclemgmt.vercel.app/bolero-attendance.apk",
    "releaseNotes": "Alternating-day Replace KM, custom Replace price, and red report highlights",
    "releaseNotesNe": "सुधारहरू र नयाँ सुविधाहरू (v1.3.0)"
};

  return NextResponse.json(versionData, {
    headers: {
      'Cache-Control': 'no-store, max-age=0',
    },
  });
}
