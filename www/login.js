const firebaseConfig = {
  apiKey: "AIzaSyDGQ4Gz3nObEVDtgF-lXVpRxC7hWDb3Qq0",
  authDomain: "crashly-ff7a1.firebaseapp.com",
  projectId: "crashly-ff7a1",
  storageBucket: "crashly-ff7a1.firebasestorage.app",
  messagingSenderId: "240355263846",
  appId: "1:240355263846:web:653a98cd301f36a66634a7",
  measurementId: "G-8GLE5ZW22H"
};

const form = document.getElementById("login-form");
const errorMsg = document.getElementById("error-msg");
const button = document.querySelector(".login-btn");
let auth = null;
let signInWithEmailAndPasswordFn = null;

function readableAuthError(code) {
  if (code === "auth/user-not-found") return "Usuario no encontrado";
  if (code === "auth/wrong-password") return "Contraseña incorrecta";
  if (code === "auth/invalid-credential") return "Correo o contraseña incorrectos";
  if (code === "auth/invalid-email") return "Correo inválido";
  return "Error al iniciar sesión";
}

async function loadFirebaseAuth() {
  try {
    const appModule = await import("https://www.gstatic.com/firebasejs/12.12.0/firebase-app.js");
    const authModule = await import("https://www.gstatic.com/firebasejs/12.12.0/firebase-auth.js");
    const app = appModule.initializeApp(firebaseConfig);
    auth = authModule.getAuth(app);
    signInWithEmailAndPasswordFn = authModule.signInWithEmailAndPassword;
  } catch (error) {
    console.error("Firebase no disponible.", error);
    errorMsg.textContent = "No se pudo cargar Firebase. Verifica conexión e inténtalo de nuevo.";
    button.disabled = true;
  }
}

async function submitLogin(event) {
  event.preventDefault();

  const email = document.getElementById("email").value.trim();
  const password = document.getElementById("password").value;

  button.disabled = true;
  button.textContent = "Entrando...";
  errorMsg.textContent = "";

  try {
    if (!auth || !signInWithEmailAndPasswordFn) {
      throw new Error("Firebase no está listo");
    }

    const credential = await signInWithEmailAndPasswordFn(auth, email, password);
    const token = await credential.user.getIdToken(true);

    localStorage.setItem("protohk_token", token);
    localStorage.setItem("protohk_uid", credential.user.uid);
    window.location.href = "index.html";
  } catch (error) {
    console.warn("Login Firebase falló.", error);
    errorMsg.textContent = readableAuthError(error.code) || "No se pudo iniciar sesión";
    button.disabled = false;
    button.textContent = "Iniciar sesión";
  }
}

await loadFirebaseAuth();
form.addEventListener("submit", submitLogin);
