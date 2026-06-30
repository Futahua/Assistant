\<!DOCTYPE html\>
```{=html}
<html lang="en">
```
```{=html}
<head>
```
```{=html}
<meta charset="UTF-8">
```
```{=html}
<meta name="viewport" content="width=device-width, initial-scale=1.0">
```
```{=html}
<title>
```
Dino Game
```{=html}
</title>
```
```{=html}
<style>body {    margin: 0;    overflow: hidden;    background: #f7f7f7;    font-family: Arial, sans-serif;}#game {    position: relative;    width: 100vw;    height: 300px;    border-bottom: 3px solid #333;    overflow: hidden;}#dino {    position: absolute;    bottom: 0;    left: 50px;    width: 50px;    height: 50px;    background: #333;}.cactus {    position: absolute;    bottom: 0;    width: 25px;    height: 60px;    background: green;}#score {    position: absolute;    top: 20px;    right: 20px;    font-size: 24px;}</style>
```
```{=html}
</head>
```
```{=html}
<body>
```
```{=html}
<div id="game">
```
    <div id="score">0</div>    <div id="dino"></div></div><script>const dino = document.getElementById("dino");const scoreEl = dnow turn it into a txt fileocument.getElementById("score");let jumping = false;let score = 0;let gameOver = false;let speed = 6;document.addEventListener("keydown", e => {    if ((e.code === "Space" || e.code === "ArrowUp") && !jumping) {        jump();    }});function jump() {    jumping = true;    let position = 0;    const up = setInterval(() => {        if (position >= 150) {            clearInterval(up);            const down = setInterval(() => {                if (position <= 0) {                    clearInterval(down);                    jumping = false;                } else {                    position -= 5;                    dino.style.bottom = position + "px";                }            }, 20);        } else {            position += 5;            dino.style.bottom = position + "px";        }    }, 20);}function createCactus() {    if (gameOver) return;    const cactus = document.createElement("div");    cactus.classList.add("cactus");    let cactusLeft =
