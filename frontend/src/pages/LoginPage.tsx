import React, { useEffect } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useAuth } from "../contexts/AuthContext";
import { LogIn } from "lucide-react";
import { takeReturnTarget } from "../services/returnTarget";

const LoginPage: React.FC = () => {
  const { user, login, isLoading } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const error = searchParams.get("error");
  const providerUnavailable = error === "provider_unavailable";
  const deactivated = error === "deactivated";
  const pending = error === "pending";

  useEffect(() => {
    // Already signed in: on to the page the reader asked for, or home
    if (user) {
      navigate(takeReturnTarget() ?? "/", { replace: true });
    }
  }, [user, navigate]);

  if (isLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-newspaper-50">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-newspaper-900"></div>
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-newspaper-50 px-4">
      <div className="max-w-md w-full">
        <div
          className="bg-white shadow-2xl"
          style={{
            boxShadow:
              "0 0 0 1px #1c1917, 0 0 0 4px #1c1917, 0 20px 25px -5px rgba(0, 0, 0, 0.1)",
          }}
        >
          {/* Header with logo */}
          <div className="bg-white py-8 px-6 pb-6">
            <div className="text-center">
              <img
                src="/logo.png"
                alt="Curio - Your Personalized News Digest"
                className="h-32 w-auto mx-auto mb-1"
              />
              <p className="text-sm text-newspaper-600 font-serif italic">
                Your Personalized News Digest
              </p>
            </div>
          </div>

          {/* Divider - double line like newspaper */}
          <div className="border-t border-b border-newspaper-900 mx-6">
            <div className="border-t border-newspaper-900 my-0.5"></div>
          </div>

          {/* Content */}
          <div className="p-8">
            <h2 className="text-2xl font-serif font-bold text-center text-newspaper-900 mb-4 border-b-2 border-newspaper-300 pb-2">
              Sign in to continue
            </h2>

            <p className="text-center text-newspaper-700 mb-8 font-serif">
              Please authenticate to access your personalized news feed
            </p>

            {providerUnavailable && (
              <p
                role="alert"
                className="mb-6 px-4 py-3 border border-red-300 bg-red-50 text-red-800 text-sm text-center"
              >
                The login service did not respond. Please try again.
              </p>
            )}

            {deactivated && (
              <p
                role="alert"
                className="mb-6 px-4 py-3 border border-red-300 bg-red-50 text-red-800 text-sm text-center"
              >
                Your account has been deactivated. Please contact the
                administrator of this Curio.
              </p>
            )}

            {pending && (
              <p
                role="alert"
                className="mb-6 px-4 py-3 border border-amber-300 bg-amber-50 text-amber-900 text-sm text-center"
              >
                Your account is waiting for approval. An administrator of this
                Curio has to approve it before you can read your newspaper.
              </p>
            )}

            <button
              onClick={login}
              className="w-full flex items-center justify-center gap-3 px-6 py-3 bg-newspaper-900 text-white text-lg font-semibold hover:bg-newspaper-700 transition-colors"
            >
              <LogIn className="w-6 h-6" />
              Sign in with Pocket ID
            </button>

            <p className="mt-6 text-center text-xs text-newspaper-500 font-serif">
              Secure authentication via OAuth2 / OpenID Connect
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};

export default LoginPage;
