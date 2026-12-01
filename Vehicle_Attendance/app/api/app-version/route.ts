import { NextResponse } from 'next/server';

export async function GET() {
  const versionData = {
    "version": "1.3.2",
    "buildNumber": 7,
    "releaseDate": "2026-11-29",
    "apkUrl": "https://vehiclemgmt.vercel.app/bolero-attendance.apk",
    "releaseNotes": "Use PackageInfo for real version check and improve OTA install flow",
    "releaseNotesNe": "सुधारहरू र नयाँ सुविधाहरू (v1.3.2)"
};

  return NextResponse.json(versionData, {
    headers: {
      'Cache-Control': 'no-store, max-age=0',
    },
  });
}
