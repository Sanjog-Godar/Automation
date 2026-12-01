import { NextResponse } from 'next/server';

export async function GET() {
  const versionData = {
    "version": "1.3.3",
    "buildNumber": 8,
    "releaseDate": "2026-12-01",
    "apkUrl": "https://vehiclemgmt.vercel.app/bolero-attendance.apk",
    "releaseNotes": "Fuel difference display and Android 10 PackageInstaller OTA fix",
    "releaseNotesNe": "सुधारहरू र नयाँ सुविधाहरू (v1.3.3)"
};

  return NextResponse.json(versionData, {
    headers: {
      'Cache-Control': 'no-store, max-age=0',
    },
  });
}
