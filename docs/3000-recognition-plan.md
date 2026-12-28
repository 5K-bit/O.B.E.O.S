# 3000: recognising faces and voices (planned, not started)

The operator wants 3000 to recognise faces, know people by name, and recognise voices. This comes after the Windows and Linux versions of OBEOS are complete.

## Order

1. **Find faces** and count them. No identities.
2. **Know people by name**, only those who were added on purpose.
3. **Recognise who is speaking.** 3000 has no microphone input yet, so this is the largest step.
4. Emotions, if still wanted. A guess from a face is unreliable, so it must never decide anything.

## Rules

- Everything runs on this computer. Off until the operator turns it on.
- Only people who agreed are added. Everyone else stays "unknown", and nothing is kept about them.
- A person can be removed completely. **So names, face data and voice data never go into the OBEOS event log**, which can never be deleted from. An event carries a random ID, and 3000 keeps the name that belongs to it.
- Recognising a face or voice never unlocks or approves anything. A photo or recording can fool it.

## Starting points

| Resource | Verdict |
|---|---|
| OpenCV's own YuNet (finds faces) and SFace (compares them) | **Try first.** 3000 already installs OpenCV, and version 4.11 has both classes on Windows and Linux. Needs two model files from [opencv_zoo](https://github.com/opencv/opencv_zoo), licensed MIT and Apache 2.0 |
| [face_recognition](https://github.com/ageitgey/face_recognition) | Fallback. MIT. Simple, but needs dlib, and its README says Windows is not officially supported. It also says it works poorly on children and that accuracy may vary between ethnic groups |
| [Human Face Emotions](https://www.kaggle.com/datasets/samithsachidanandan/human-face-emotions) | Only for step 4. Licence and contents not checked |
| [AI Research Dataset Directory](https://www.kaggle.com/datasets/rajandasguptaml/ai-research-dataset-directory) | By its title, a list for finding datasets. Contents not checked |
| [Natural Questions](https://www.kaggle.com/datasets/validmodel/the-natural-questions-dataset) | By its title, for answering questions. Not useful for 3000 |
| [Cosmetic skin tone](https://www.kaggle.com/datasets/manaswinsripatnala/cosmetic-skin-tone-recommender-dataset) | By its title, for cosmetics. Not useful for 3000 |

No training is needed for steps 1 and 2: the models are ready-made, and a few photos of each person are enough to add them. What is needed is a small test set of our own, in different light and with different people, to measure how often it is wrong before anyone relies on it.
